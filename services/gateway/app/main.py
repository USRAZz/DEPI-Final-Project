import hmac
import os
from datetime import UTC, datetime

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, ValidationError
from securefin_contracts import (
    ApprovalRequest,
    ApprovalResult,
    AuditEvent,
    AuthorizeRequest,
    BankChangeProposal,
    BankChangeResult,
    BankChangeReview,
    Decision,
    ExecuteCheckRequest,
    ExecuteCheckResult,
    GatewayDecision,
    ToolName,
)
from securefin_contracts.actions import CreatePaymentParams

from .approvals import ApprovalDenied, ApprovalKeyError, execute_check, load_hmac_key, submit_approval
from .audit_log import InMemoryAuditLog, PostgresAuditLog, first_broken
from .bank_control import propose_change, review_change
from .db import build_engine
from .payments_client import PaymentNotFoundError, PaymentsUnavailableError, build_payments_client
from .policy import BASE_CURRENCY, get_policy
from .risk_client import RiskUnavailableError, build_risk_client
from .stores import DuplicateApprovalError, InMemoryApprovalStore, PostgresApprovalStore

app = FastAPI(title="SecureFin Security Gateway")

POLICY = get_policy()  # fails at start-up if policies/ is missing or invalid (fail closed)
RISK_CLIENT = build_risk_client(POLICY.defaults.gateway.timeout_ms)
PAYMENTS_CLIENT = build_payments_client(POLICY.defaults.gateway.timeout_ms)
# DATABASE_URL set -> the approvals and audit_log tables (migration 0001); otherwise in memory (local runs, tests).
ENGINE = build_engine()
APPROVAL_STORE = (PostgresApprovalStore(ENGINE, POLICY.defaults.approvals.approval_expiry_hours) if ENGINE
                  else InMemoryApprovalStore())
AUDIT_LOG = PostgresAuditLog(ENGINE) if ENGINE else InMemoryAuditLog()


def _audit(action: str, company_id: int | None, user_id: int | None, decision: str, result: str,
           parameters: dict) -> None:
    """Every approval / execute-check outcome is recorded (issue #16). Without a company there is no tenant
    chain to append to, and the request is refused anyway (approver company is required)."""
    if company_id is None:
        return
    AUDIT_LOG.append(AuditEvent(user_id=user_id, company_id=company_id, action=action, decision=decision,
                                result=result[:500], parameters=parameters, source_service="gateway",
                                tool_call=action))


CALLER_TOKEN_ENV = "GATEWAY_SERVICE_TOKEN"


def require_caller_token(x_service_token: str | None = Header(default=None)) -> None:
    """Only the api may ask for decisions. The request bodies carry approver id, role and company, which the
    gateway takes as given, so an anonymous caller could otherwise forge approvals. Not configured = closed."""
    expected = os.environ.get(CALLER_TOKEN_ENV, "")
    if not expected:
        raise HTTPException(status_code=503, detail=[f"{CALLER_TOKEN_ENV} is not configured: nothing allowed"])
    if not x_service_token or not hmac.compare_digest(x_service_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail=["invalid service token"])


CallerToken = [Depends(require_caller_token)]


@app.get("/health")
def health():
    return {"service": "gateway", "status": "ok"}


@app.post("/v1/authorize", response_model=GatewayDecision, dependencies=CallerToken)
def authorize(req: AuthorizeRequest) -> GatewayDecision:
    passed: list[str] = []
    # 1. Identity & role allowlist
    if req.action.tool not in POLICY.tools_for(req.role):
        return GatewayDecision(decision=Decision.BLOCK, reasons=[f"role '{req.role.value}' may not call {req.action.tool.value}"])
    passed.append("role_allowlist")
    # 2. Parameter validation
    if req.action.tool == ToolName.CREATE_PAYMENT_REQUEST:
        try:
            params = CreatePaymentParams.model_validate(req.action.params)
        except ValidationError as e:
            return GatewayDecision(decision=Decision.BLOCK, reasons=[f"invalid parameters: {e.error_count()} error(s)"], checks_passed=passed)
        passed.append("param_validation")
        # 3. Approvals from policy
        approvers = POLICY.required_approvers(params.amount, params.currency)
        reasons: list[str] = []
        if params.currency != BASE_CURRENCY:
            reasons.append(f"currency {params.currency} is not {BASE_CURRENCY}: two approvers required")
        elif approvers == 2:
            reasons.append("amount above dual-approval threshold")
        # 4. Risk score — an unreachable or broken risk service holds the payment (never fails open)
        risk_score: float | None = None
        try:
            risk = RISK_CLIENT.score(params.invoice_id)
        except RiskUnavailableError:
            reasons.append("risk service unavailable: payment held for review")
        else:
            risk_score = risk.score
            passed.append("risk_check")
            if risk.score >= POLICY.defaults.risk.hold_score:
                reasons.append(f"high risk score {risk.score:g}: held for review")
        # TODO: maker-checker, HMAC
        if not reasons:
            reasons.append("all payment requests need one approval (stub policy)")
        return GatewayDecision(decision=Decision.PENDING_APPROVAL, reasons=reasons, checks_passed=passed,
                               risk_score=risk_score, required_approvers=approvers)
    return GatewayDecision(decision=Decision.ALLOW, checks_passed=passed)


def _load_payment(payment_request_id: int):
    try:
        return PAYMENTS_CLIENT.get(payment_request_id)
    except PaymentNotFoundError:
        raise HTTPException(status_code=404, detail=["payment request not found"]) from None
    except PaymentsUnavailableError:
        raise HTTPException(status_code=503, detail=["payment service unavailable: nothing approved"]) from None


def _signing_key() -> bytes:
    try:
        return load_hmac_key()
    except ApprovalKeyError:
        raise HTTPException(status_code=503, detail=["approval signing unavailable: nothing approved"]) from None


@app.post("/v1/approvals/{payment_request_id}", response_model=ApprovalResult, dependencies=CallerToken)
def approve(payment_request_id: int, req: ApprovalRequest) -> ApprovalResult:
    params = {"payment_request_id": payment_request_id, "approve": req.approve}
    try:
        result = _approve(payment_request_id, req)
    except HTTPException as e:
        _audit("approval", req.company_id, req.approver_id, "BLOCK", f"{e.status_code}: {'; '.join(e.detail)}", params)
        raise
    # shortcut: the approval row and its audit entry are two transactions; an audit failure after a stored
    # approval returns 500 and leaves the approval without an entry. One shared transaction fixes it.
    _audit("approval", req.company_id, req.approver_id, result.status.value,
           "; ".join(result.reasons) or f"{result.approvals_received}/{result.approvals_required} approvals", params)
    return result


def _approve(payment_request_id: int, req: ApprovalRequest) -> ApprovalResult:
    if req.payment_request_id != payment_request_id:
        raise HTTPException(status_code=422, detail=["payment request id in path and body differ"])
    key = _signing_key()
    payment = _load_payment(payment_request_id)
    existing = APPROVAL_STORE.list(payment_request_id, company_id=payment.company_id)
    try:
        result, record = submit_approval(req, payment, existing, POLICY, key, datetime.now(UTC))
    except ApprovalDenied as e:
        raise HTTPException(status_code=403, detail=e.reasons) from None
    if record is not None:
        try:
            APPROVAL_STORE.add(record, company_id=payment.company_id)
        except DuplicateApprovalError:
            raise HTTPException(status_code=409, detail=["this approver has already decided"]) from None
    return result


@app.post("/v1/execute-check", response_model=ExecuteCheckResult, dependencies=CallerToken)
def execute_check_endpoint(req: ExecuteCheckRequest) -> ExecuteCheckResult:
    """The api calls this right before executing a payment. Anything but allowed=true means do not pay."""
    params = {"payment_request_id": req.payment_request_id}
    try:
        key = _signing_key()
        payment = _load_payment(req.payment_request_id)
    except HTTPException as e:
        _audit("execute_check", req.company_id, req.requested_by, "BLOCK", f"{e.status_code}: {'; '.join(e.detail)}",
               params)
        raise
    result = execute_check(req, payment, APPROVAL_STORE.list(req.payment_request_id, company_id=payment.company_id),
                           POLICY, key, datetime.now(UTC))
    _audit("execute_check", req.company_id, req.requested_by, "ALLOW" if result.allowed else "BLOCK",
           "; ".join(result.reasons) or "allowed", params)
    return result


@app.post("/v1/bank-changes/propose", response_model=BankChangeResult)
def bank_change_propose(req: BankChangeProposal) -> BankChangeResult:
    """A vendor bank account was added or replaced. The answer is BLOCK or a 48 hour hold, never ALLOW.

    The api applies new_status/hold_until to bank_accounts. The audit entry is written before the answer is
    returned, so an audit failure (500) means the api changes nothing.
    """
    result = propose_change(req, POLICY, datetime.now(UTC))
    _audit("bank_change_propose", req.company_id, req.user_id, result.decision.value, "; ".join(result.reasons),
           {"vendor_id": req.vendor_id, "bank_account_id": req.bank_account_id,
            "hold_until": result.hold_until.isoformat() if result.hold_until else None})  # never the IBAN
    return result


@app.post("/v1/bank-changes/{bank_account_id}/review", response_model=BankChangeResult)
def bank_change_review(bank_account_id: int, req: BankChangeReview) -> BankChangeResult:
    """A second person confirms (approve=true) or rejects a held account. ALLOW means the api may set new_status."""
    if req.bank_account_id != bank_account_id:
        raise HTTPException(status_code=422, detail=["bank account id in path and body differ"])
    result = review_change(req, POLICY, datetime.now(UTC))
    _audit("bank_change_review", req.company_id, req.reviewer_id, result.decision.value, "; ".join(result.reasons),
           {"vendor_id": req.vendor_id, "bank_account_id": bank_account_id, "approve": req.approve,
            "requested_by": req.requested_by})
    return result


class AuditVerifyRequest(BaseModel):
    company_id: int = Field(gt=0)


@app.post("/v1/audit/verify")
def audit_verify(req: AuditVerifyRequest, x_service_token: str | None = Header(default=None)) -> dict:
    """Re-check one company's audit hash chain (called by the nightly n8n integrity run; read-only).

    AUDIT_VERIFY_TOKEN is accepted here and nowhere else (the api's GATEWAY_SERVICE_TOKEN is not accepted here).
    Without it configured the endpoint is closed.
    """
    expected = os.environ.get("AUDIT_VERIFY_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail=["audit verification is not configured"])
    if not x_service_token or not hmac.compare_digest(x_service_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail=["invalid service token"])
    entries = AUDIT_LOG.entries(req.company_id)  # one read, so the verdict and the count describe the same rows
    broken = first_broken(entries)
    return {"ok": broken is None, "company_id": req.company_id, "entries": len(entries),
            "first_broken_index": broken, "first_broken_id": None if broken is None else entries[broken].id,
            "head_hash": entries[-1].entry_hash if entries else None}
