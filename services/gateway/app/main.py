import hmac
import logging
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
from .idempotency import IdempotencyCache, RequestIdConflictError
from .payments_client import PaymentNotFoundError, PaymentsUnavailableError, build_payments_client
from .policy import BASE_CURRENCY, get_policy
from .risk_client import RiskUnavailableError, build_risk_client
from .security import require_service_token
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
IDEMPOTENCY = IdempotencyCache()
log = logging.getLogger("gateway")


def _audit(action: str, company_id: int | None, user_id: int | None, decision: str, result: str,
           parameters: dict) -> None:
    """Every approval / execute-check outcome is recorded (issue #16). Without a company there is no tenant
    chain to append to, and the request is refused anyway (approver company is required)."""
    if company_id is None:
        return
    AUDIT_LOG.append(AuditEvent(user_id=user_id, company_id=company_id, action=action, decision=decision,
                                result=result[:500], parameters=parameters, source_service="gateway",
                                tool_call=action))


def _audit_best_effort(*args) -> None:
    """For paths that already refuse the request: a failing audit write must not hide the refusal."""
    try:
        _audit(*args)
    except Exception:
        log.exception("audit write failed on a refusal path")


@app.get("/health")
def health():
    return {"service": "gateway", "status": "ok"}


def _decide(req: AuthorizeRequest) -> GatewayDecision:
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
        reasons: list[str] = []
        # 3. Risk score — an unreachable or broken risk service never fails open: it counts as high risk
        risk_score: float | None = None
        try:
            risk = RISK_CLIENT.score(params.invoice_id)
        except RiskUnavailableError:
            reasons.append("risk service unavailable: two approvers required")
        else:
            risk_score = risk.score
            passed.append("risk_check")
            if risk.score >= POLICY.defaults.risk.hold_score:
                reasons.append(f"high risk score {risk.score:g}: two approvers required")
        # 4. Approvals from policy (amount, currency and risk; approvals.py counts with the same rule)
        approvers = POLICY.required_approvers(params.amount, params.currency, risk_score)
        if params.currency != BASE_CURRENCY:
            reasons.append(f"currency {params.currency} is not {BASE_CURRENCY}: two approvers required")
        elif params.amount > POLICY.defaults.approvals.two_approver_threshold_egp:
            reasons.append("amount above dual-approval threshold")
        # TODO: maker-checker, HMAC
        if not reasons:
            reasons.append("all payment requests need one approval (stub policy)")
        return GatewayDecision(decision=Decision.PENDING_APPROVAL, reasons=reasons, checks_passed=passed,
                               risk_score=risk_score, required_approvers=approvers)
    return GatewayDecision(decision=Decision.ALLOW, checks_passed=passed)


def _authorize_params(req: AuthorizeRequest) -> dict:
    """What the audit log records about a request. Free-text tool parameters are never copied (PII risk)."""
    params: dict = {"tool": req.action.tool.value, "request_id": req.request_id, "role": req.role.value}
    if req.action.tool == ToolName.CREATE_PAYMENT_REQUEST:
        try:
            p = CreatePaymentParams.model_validate(req.action.params)
            params.update(invoice_id=p.invoice_id, vendor_id=p.vendor_id, amount=str(p.amount), currency=p.currency)
        except ValidationError:
            params["param_keys"] = sorted(req.action.params)
    return params


@app.post("/v1/authorize", response_model=GatewayDecision, dependencies=[Depends(require_service_token)])
def authorize(req: AuthorizeRequest) -> GatewayDecision:
    """Same request_id and payload returns the first decision; a different payload is a conflict (409).

    Fail closed: a crash blocks the action, and so does an audit log that cannot be written."""
    try:
        cached = IDEMPOTENCY.get(req)
    except RequestIdConflictError:
        raise HTTPException(status_code=409, detail=["request_id was already used with a different request"]) from None
    if cached is not None:
        return cached
    try:
        decision = _decide(req)
        entry = AUDIT_LOG.append(AuditEvent(
            user_id=req.user_id, company_id=req.company_id, action="authorize", tool_call=req.action.tool.value,
            decision=decision.decision.value, result="; ".join(decision.reasons)[:500] or "ok",
            risk_level=None, parameters=_authorize_params(req), source_service="gateway"))
    except Exception:
        log.exception("authorize failed")
        return GatewayDecision(decision=Decision.BLOCK, reasons=["gateway error: action blocked"])
    decision = decision.model_copy(update={"audit_entry_id": entry.id})
    IDEMPOTENCY.put(req, decision)
    return decision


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


@app.post("/v1/approvals/{payment_request_id}", response_model=ApprovalResult,
          dependencies=[Depends(require_service_token)])
def approve(payment_request_id: int, req: ApprovalRequest) -> ApprovalResult:
    params = {"payment_request_id": payment_request_id, "approve": req.approve}
    # The entry goes into the payment's real company chain (not the company the caller claims), so a wrong or
    # forged company cannot fill another tenant's log. The claim is recorded in the parameters.
    ctx: dict = {"company_id": req.company_id}
    if req.company_id is not None:
        params["claimed_company_id"] = req.company_id
    try:
        result = _approve(payment_request_id, req, ctx)
    except HTTPException as e:
        _audit_best_effort("approval", ctx["company_id"], req.approver_id, "BLOCK",
                           f"{e.status_code}: {'; '.join(e.detail)}", params)
        raise
    except Exception:
        log.exception("approval failed")
        _audit_best_effort("approval", ctx["company_id"], req.approver_id, "BLOCK", "503: gateway error", params)
        raise HTTPException(status_code=503, detail=["gateway error: nothing approved"]) from None
    # shortcut: the approval row and its audit entry are two transactions; an audit failure after a stored
    # approval returns 500 and leaves the approval without an entry. One shared transaction fixes it.
    _audit("approval", ctx["company_id"], req.approver_id, result.status.value,
           "; ".join(result.reasons) or f"{result.approvals_received}/{result.approvals_required} approvals", params)
    return result


def _approve(payment_request_id: int, req: ApprovalRequest, ctx: dict) -> ApprovalResult:
    if req.payment_request_id != payment_request_id:
        raise HTTPException(status_code=422, detail=["payment request id in path and body differ"])
    key = _signing_key()
    payment = _load_payment(payment_request_id)
    ctx["company_id"] = payment.company_id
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


@app.post("/v1/execute-check", response_model=ExecuteCheckResult, dependencies=[Depends(require_service_token)])
def execute_check_endpoint(req: ExecuteCheckRequest) -> ExecuteCheckResult:
    """The api calls this right before executing a payment. Anything but allowed=true means do not pay."""
    params = {"payment_request_id": req.payment_request_id, "claimed_company_id": req.company_id}
    company_id: int | None = req.company_id
    try:
        key = _signing_key()
        payment = _load_payment(req.payment_request_id)
        company_id = payment.company_id          # audit into the payment's real company chain
        result = execute_check(req, payment, APPROVAL_STORE.list(req.payment_request_id, company_id=company_id),
                               POLICY, key, datetime.now(UTC))
        _audit("execute_check", company_id, req.requested_by, "ALLOW" if result.allowed else "BLOCK",
               "; ".join(result.reasons) or "allowed", params)
    except HTTPException as e:
        _audit_best_effort("execute_check", company_id, req.requested_by, "BLOCK",
                           f"{e.status_code}: {'; '.join(e.detail)}", params)
        raise
    except Exception:  # fail closed: a crash (database down, audit not writable) must never read as "allowed"
        log.exception("execute-check failed")
        return ExecuteCheckResult(allowed=False, reasons=["gateway error: do not execute"])
    return result


@app.post("/v1/bank-changes/propose", response_model=BankChangeResult,
          dependencies=[Depends(require_service_token)])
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


@app.post("/v1/bank-changes/{bank_account_id}/review", response_model=BankChangeResult,
          dependencies=[Depends(require_service_token)])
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


# ---- audit log for the api: events the gateway did not decide itself, and the screens' read ----------------------

API_EVENTS = {"payments_export", "invoice_upload", "invoice_reread", "invoice_review", "bank_change_request",
              "bank_change_confirm", "bank_change_reject", "vendor_create", "user_invite", "user_update",
              "payment_proposal"}


class ApiAuditEvent(BaseModel):
    company_id: int = Field(gt=0)
    user_id: int | None = Field(default=None, gt=0)
    action: str = Field(max_length=100)
    result: str = Field(default="", max_length=500)
    parameters: dict = Field(default_factory=dict)  # masked by the api (no IBANs, no free text)


@app.post("/v1/audit/events", dependencies=[Depends(require_service_token)])
def audit_event(req: ApiAuditEvent) -> dict:
    """The api records what it did on its own (exports, uploads, bank changes, user changes) into the same chain.
    Only a fixed list of actions is accepted, so the caller cannot write entries that look like gateway decisions."""
    if req.action not in API_EVENTS:
        raise HTTPException(status_code=422, detail=[f"unknown audit action: {req.action}"])
    try:
        entry = AUDIT_LOG.append(AuditEvent(user_id=req.user_id, company_id=req.company_id, action=req.action,
                                            decision=None, result=req.result[:500] or "ok", parameters=req.parameters,
                                            source_service="api"))
    except Exception:
        log.exception("audit event failed")
        raise HTTPException(status_code=503, detail=["audit log unavailable: nothing recorded"]) from None
    return {"id": entry.id, "entry_hash": entry.entry_hash}


@app.get("/v1/audit/entries", dependencies=[Depends(require_service_token)])
def audit_entries(company_id: int, limit: int = 200) -> dict:
    """One company's entries, newest first, with the chain check over all of them (read-only)."""
    limit = max(1, min(limit, 1000))
    entries = AUDIT_LOG.entries(company_id)
    broken = first_broken(entries)
    return {"company_id": company_id, "total": len(entries), "chain_ok": broken is None,
            "first_broken_id": None if broken is None else entries[broken].id,
            "head_hash": entries[-1].entry_hash if entries else None,
            "entries": [e.model_dump(mode="json") for e in reversed(entries[-limit:])]}
