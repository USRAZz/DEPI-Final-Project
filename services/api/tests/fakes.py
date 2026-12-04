"""In-process stand-in for services/gateway, for tests only.

Follows the gateway's approval rules closely enough to test the api's side: it reads the
payment the way the gateway does (PaymentRequestInfo) and answers with the same shapes and
refusals (ApprovalRefused carries the HTTP status the real gateway would return).
"""

from decimal import Decimal

from app.gateway import ApprovalRefused, GatewayUnavailable
from app.store import DataStore
from securefin_contracts import (
    ApprovalRequest,
    ApprovalResult,
    ApprovalStatus,
    AuthorizeRequest,
    Decision,
    ExecuteCheckRequest,
    ExecuteCheckResult,
    GatewayDecision,
    InvoiceStatus,
    Role,
)
from securefin_contracts.actions import CreatePaymentParams

CREATOR_ROLES = {Role.ACCOUNTANT, Role.ADMIN}  # policies/role_tools.yaml: who may call create_payment_request

DUAL_APPROVAL_LIMIT = Decimal("10000")
HOLD_SCORE = 70  # policies/defaults.yaml risk.hold_score: at or above it, or with no score, two approvers


class FakeGateway:
    def __init__(self, store: DataStore, risk_score: float = 10):
        self._store = store
        self.decisions: dict[int, list[ApprovalRequest]] = {}
        self.sent: list[ApprovalRequest | ExecuteCheckRequest | AuthorizeRequest] = []
        self.events: list[dict] = []
        self.risk_score = risk_score
        self.request_ids: set[str] = set()

    def authorize(self, req: AuthorizeRequest) -> GatewayDecision:
        self.sent.append(req)
        if req.request_id in self.request_ids:
            return GatewayDecision(decision=Decision.BLOCK, reasons=["request_id was already used"])
        self.request_ids.add(req.request_id)
        if req.role not in CREATOR_ROLES:
            return GatewayDecision(decision=Decision.BLOCK,
                                   reasons=[f"role '{req.role.value}' may not call {req.action.tool.value}"])
        params = CreatePaymentParams.model_validate(req.action.params)
        required = self._required(params.amount, params.currency, self.risk_score)
        reasons = ["amount above dual-approval threshold"] if required == 2 else ["all payment requests need approval"]
        if self.risk_score >= 70:
            reasons.append(f"high risk score {self.risk_score:g}: held for review")
        return GatewayDecision(decision=Decision.PENDING_APPROVAL, reasons=reasons, risk_score=self.risk_score,
                               required_approvers=required, checks_passed=["role_allowlist", "param_validation"])

    def record_event(self, company_id, user_id, action, result, parameters) -> None:
        self.events.append({"id": len(self.events) + 1, "company_id": company_id, "user_id": user_id,
                            "action": action, "result": result, "parameters": parameters, "decision": None,
                            "timestamp": "2026-12-01T00:00:00Z"})

    def audit_entries(self, company_id, limit) -> dict:
        mine = [e for e in self.events if e["company_id"] == company_id]
        return {"company_id": company_id, "total": len(mine), "chain_ok": True, "first_broken_id": None,
                "head_hash": None, "entries": list(reversed(mine))[:limit]}

    def _payment(self, payment_request_id: int):
        record = self._store.payment_request_by_id(payment_request_id)
        if record is None:
            raise ApprovalRefused(404, ["payment request not found"])
        risk = self._store.risk(payment_request_id)  # as the api's GET /payments/{id} gives it to the gateway
        return record.info().model_copy(update={"risk_score": risk.score if risk else None})

    @staticmethod
    def _required(amount: Decimal, currency: str, risk_score: float | None = 0.0) -> int:
        """The real gateway's rule (policy.required_approvers): foreign currency, high or unknown risk, or above
        the limit means two approvers."""
        if currency != "EGP" or risk_score is None or risk_score >= HOLD_SCORE:
            return 2
        return 2 if amount > DUAL_APPROVAL_LIMIT else 1

    def submit_approval(self, req: ApprovalRequest) -> ApprovalResult:
        self.sent.append(req)
        payment = self._payment(req.payment_request_id)
        if req.approver_role is None or req.company_id is None:
            raise ApprovalRefused(403, ["approver role and company are required"])
        if req.company_id != payment.company_id:
            raise ApprovalRefused(403, ["approver belongs to a different company"])
        if req.approver_role not in {Role.ADMIN, Role.APPROVER}:
            raise ApprovalRefused(403, [f"role '{req.approver_role.value}' may not approve payments"])
        if req.approver_id == payment.creator_id:
            raise ApprovalRefused(403, ["maker-checker: the creator cannot approve their own payment request"])
        if payment.status != InvoiceStatus.PENDING_APPROVAL:
            raise ApprovalRefused(403, [f"payment request is {payment.status.value}, not awaiting approval"])
        existing = self.decisions.setdefault(req.payment_request_id, [])
        if any(d.approver_id == req.approver_id for d in existing):
            raise ApprovalRefused(403, ["this approver has already decided on this payment request"])

        existing.append(req)
        required = self._required(payment.amount, payment.currency, payment.risk_score)
        received = sum(d.approve for d in existing)
        if not req.approve:
            status, reasons = ApprovalStatus.REJECTED, ["rejected by approver"]
        else:
            status = ApprovalStatus.APPROVED if received >= required else ApprovalStatus.PENDING_APPROVAL
            reasons = []
        return ApprovalResult(payment_request_id=payment.id, status=status, approvals_received=received,
                              approvals_required=required, reasons=reasons)

    def execute_check(self, req: ExecuteCheckRequest) -> ExecuteCheckResult:
        self.sent.append(req)
        payment = self._payment(req.payment_request_id)
        decisions = self.decisions.get(req.payment_request_id, [])
        reasons = []
        if req.company_id != payment.company_id:
            return ExecuteCheckResult(allowed=False, reasons=["different company"])
        if payment.status != InvoiceStatus.PENDING_APPROVAL:
            reasons.append(f"payment request is {payment.status.value}, not awaiting execution")
        if any(not d.approve for d in decisions):
            reasons.append("payment request was rejected")
        required = self._required(payment.amount, payment.currency, payment.risk_score)
        received = sum(d.approve and d.approver_id != payment.creator_id for d in decisions)
        if received < required:
            reasons.append(f"{received} valid approval(s), {required} required")
        return ExecuteCheckResult(allowed=not reasons, reasons=reasons)


class DownGateway:
    """The gateway is unreachable or too slow."""

    def submit_approval(self, req):
        raise GatewayUnavailable("ConnectTimeout")

    def execute_check(self, req):
        raise GatewayUnavailable("ConnectTimeout")

    def authorize(self, req):
        return GatewayDecision(decision=Decision.BLOCK, reasons=["gateway unavailable: ConnectTimeout"])

    def record_event(self, *args):
        raise GatewayUnavailable("ConnectTimeout")

    def audit_entries(self, *args):
        raise GatewayUnavailable("ConnectTimeout")


def migrated_postgres(url: str):
    """A fresh schema in the PostgreSQL at url, built by the real migrations (roles, row-level security)."""
    import os
    from pathlib import Path

    from alembic import command
    from alembic.config import Config
    from app.db import make_engine

    api = Path(__file__).resolve().parents[1]
    cfg = Config(str(api / "alembic.ini"))
    cfg.set_main_option("script_location", str(api / "migrations"))
    os.environ["DATABASE_URL"] = url
    engine = make_engine(url)
    with engine.begin() as c:  # start from nothing, whatever an earlier run left behind
        c.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public; GRANT USAGE ON SCHEMA public TO PUBLIC")
    command.upgrade(cfg, "head")
    return engine


def sql_store_with_sample_data(url: str | None = None, data=None):
    """SqlStore with the same sample data as seeded_store(): on an in-memory SQLite database, or,
    given a url, on a fresh schema in that database (everything in its public schema is dropped first)."""
    from app.db import Base
    from app.sql_store import SqlStore
    from app.store import seeded_store
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    if url:
        engine = migrated_postgres(url)
    else:
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
    store = SqlStore(engine)
    store.load(data or seeded_store())
    return store
