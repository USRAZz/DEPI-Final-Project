import csv
import io
import logging
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from securefin_contracts import (
    ApprovalRequest,
    ApprovalResult,
    ApprovalStatus,
    AuthorizeRequest,
    BankAccount,
    BankAccountStatus,
    Decision,
    ExecuteCheckRequest,
    Invoice,
    InvoiceStatus,
    Money,
    PaymentRequestInfo,
    ProposedAction,
    RiskLevel,
    RiskScore,
    Role,
    ToolName,
    User,
)
from securefin_contracts.actions import CreatePaymentParams

from . import notify
from .deps import FinanceDep, GatewayDep, StoreDep, UserDep
from .gateway import ApprovalRefused, GatewayUnavailable
from .models import PaymentRecord
from .risk_features import require_service_token
from .schemas import (
    AccountView,
    ApprovalIn,
    ApprovalState,
    ApprovalView,
    BankChangeView,
    DashboardAlert,
    DashboardView,
    ExecutionView,
    PaymentRequestView,
    PaymentRow,
    PendingRow,
    ProposalOut,
)
from .store import DataStore, DuplicateRecord, PaymentStateConflict

router = APIRouter()
log = logging.getLogger("api")

APPROVER_ROLES = {Role.ADMIN, Role.APPROVER}
EXECUTOR_ROLES = {Role.ADMIN, Role.ACCOUNTANT}

# For the screens only (how many approvals to expect); the gateway's policy decides.
DUAL_APPROVAL_LIMIT = Decimal(os.getenv("DUAL_APPROVAL_THRESHOLD_EGP", "10000"))
RISK_HOLD_SCORE = 70  # policies/defaults.yaml risk.hold_score (the gateway reads the policy itself)
RISK_HIGH = float(os.getenv("RISK_HIGH_THRESHOLD", "70"))
RISK_MEDIUM = float(os.getenv("RISK_MEDIUM_THRESHOLD", "30"))

# An invoice in one of these states cannot get a (new) payment request.
NOT_PAYABLE = {InvoiceStatus.NEEDS_REVIEW, InvoiceStatus.PAID_SIMULATED, InvoiceStatus.REJECTED,
               InvoiceStatus.PENDING_APPROVAL}
ACTIVE_REQUEST = {InvoiceStatus.PENDING_APPROVAL, InvoiceStatus.PAID_SIMULATED}


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


def _account_view(store: DataStore, account: BankAccount) -> AccountView:
    return AccountView(**account.model_dump(), times_paid=store.times_paid(account.id))


def _verified_account(store: DataStore, request: PaymentRecord) -> BankAccount:
    # The account must still be verified AND belong to the request's vendor: the payment goes to this exact account.
    # (A verified account of another vendor in the same company is refused, the IBAN-swap case.)
    account = store.bank_account(request.bank_account_id, request.company_id)
    if account is None or account.status != BankAccountStatus.VERIFIED:
        raise HTTPException(status.HTTP_409_CONFLICT, "bank account is not verified")
    if account.vendor_id != request.vendor_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "bank account does not belong to this vendor")
    return account


def _claimant(store: DataStore, user: User, invoice_id: int) -> bool:
    """The user is the employee this invoice reimburses (they never act on their own claim)."""
    claim = store.claim_for_invoice(user.company_id, invoice_id)
    return claim is not None and claim.employee_id == user.id


def _approval_state(store: DataStore, request: PaymentRecord) -> ApprovalState:
    return _approval_state_from(request, store.approval_result(request.id), store.risk(request.id))


def _approval_state_from(request: PaymentRecord, result: ApprovalResult | None,
                         risk: RiskScore | None) -> ApprovalState:
    if result is not None:
        return ApprovalState(status=result.status, approvals_received=result.approvals_received,
                             approvals_required=result.approvals_required, reasons=result.reasons)
    # shown before the first approval; the gateway decides (same rule: amount, currency, and a high or missing risk)
    high_risk = risk is None or risk.score >= RISK_HOLD_SCORE
    expected = 2 if request.amount > DUAL_APPROVAL_LIMIT or request.currency != "EGP" or high_risk else 1
    return ApprovalState(status=ApprovalStatus.PENDING_APPROVAL, approvals_received=0, approvals_required=expected)


def record_event(gateway, user: User, action: str, result: str, parameters: dict, *, required: bool = False) -> None:
    """Into the gateway's audit chain. required=True: refuse the action when it cannot be recorded (fail closed)."""
    try:
        gateway.record_event(user.company_id, user.id, action, result, parameters)
    except GatewayUnavailable:
        if required:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                                ["audit log unavailable: nothing was done"]) from None
        log.warning("audit event %s not recorded (gateway unavailable)", action)


@router.get("/health")
def health() -> dict[str, str]:
    return {"service": "api", "status": "ok"}


@router.get("/me")
def me(user: UserDep) -> User:
    return user


# ------------------------------------------------------------------------------------------- dashboard

def _paid_at(p: PaymentRecord) -> datetime:
    return p.paid_at or p.created_at


def _month_key(d: datetime) -> str:
    return f"{d.year:04d}-{d.month:02d}"


@router.get("/dashboard")
def dashboard(user: UserDep, store: StoreDep) -> DashboardView:
    requests = store.company_requests(user.company_id)
    pending = [p for p in requests if p.status == InvoiceStatus.PENDING_APPROVAL]
    paid = [p for p in requests if p.status == InvoiceStatus.PAID_SIMULATED and p.currency == "EGP"]
    this_month = _month_key(datetime.now(UTC))
    paid_now = [p for p in paid if _month_key(_paid_at(p)) == this_month]

    months: dict[str, Decimal] = {}
    for p in paid:
        months[_month_key(_paid_at(p))] = months.get(_month_key(_paid_at(p)), Decimal("0")) + p.amount
    months.setdefault(this_month, Decimal("0"))

    alerts: list[DashboardAlert] = []
    vendors = {v.id: v for v in store.company_vendors(user.company_id)}
    for inv in store.company_invoices(user.company_id):
        if inv.status in (InvoiceStatus.FLAGGED, InvoiceStatus.NEEDS_REVIEW):
            vendor = vendors.get(inv.vendor_id or 0)
            codes = list(inv.extraction_issues) + (["DUPLICATE_INVOICE"] if inv.duplicate_of else [])
            alerts.append(DashboardAlert(kind="invoice", id=inv.id,
                                         title=vendor.name if vendor else (inv.fields.vendor if inv.fields else "—"),
                                         detail=inv.fields.invoice_no if inv.fields else f"#{inv.id}",
                                         codes=codes or [inv.status.value]))
    on_hold = store.on_hold_account_count(user.company_id)
    for vendor in vendors.values() if on_hold else ():  # one read per vendor only when some account is held
        held = [a for a in store.vendor_accounts(vendor.id, user.company_id) if a.status == BankAccountStatus.ON_HOLD]
        if held:
            alerts.append(DashboardAlert(kind="bank_change", id=vendor.id, title=vendor.name,
                                         detail=held[0].bank_name, codes=["VENDOR_CHANGE_PENDING"]))

    users = {u.id: u for u in store.company_users(user.company_id)}
    risks = store.risks_for([p.id for p in pending])
    return DashboardView(
        month_spend=Money(amount=sum((p.amount for p in paid_now), Decimal("0")).quantize(Decimal("0.01"))),
        invoices_paid=len(paid_now),
        pending_count=len(pending),
        above_limit_count=sum(p.amount > DUAL_APPROVAL_LIMIT for p in pending),
        flagged_count=store.flagged_invoice_count(user.company_id),
        on_hold_count=on_hold,
        pending=[
            PendingRow(request=p, vendor=vendors.get(p.vendor_id), created_by=users.get(p.creator_id),
                       risk=risks.get(p.id))
            for p in sorted(pending, key=lambda p: p.created_at)
        ],
        alerts=alerts,
        paid_last_months=[{"month": m, "amount": str(a.quantize(Decimal("0.01")))}
                          for m, a in sorted(months.items())[-6:]],
    )


@router.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: int, user: UserDep, store: StoreDep) -> Invoice:
    invoice = store.invoice(invoice_id, user.company_id)
    if invoice is None:
        raise _not_found("invoice")
    return invoice


# ------------------------------------------------------------------------------------------- payment requests

def _payment_view(request: PaymentRecord, store: DataStore) -> PaymentRequestView:
    account = store.bank_account(request.bank_account_id, request.company_id)
    if account is None:
        raise _not_found("bank account")
    return PaymentRequestView(
        request=request,
        vendor=store.vendor(request.vendor_id, request.company_id),
        account=_account_view(store, account),
        created_by=store.user(request.creator_id),
        risk=store.risk(request.id),
        approval=_approval_state(store, request),
        approvals=[
            ApprovalView(approver=store.user(e.approver_id), approved=e.approve, at=e.at)
            for e in store.approvals(request.id)
        ],
    )


@router.get("/payments/{request_id:int}", dependencies=[Depends(require_service_token)], include_in_schema=False)
def get_payment_info(request_id: int, store: StoreDep) -> PaymentRequestInfo:
    """Service-to-service read for the gateway (approvals and execute-check). Needs X-Service-Token."""
    request = store.payment_request_by_id(request_id)
    if request is None:
        raise _not_found("payment request")
    account = store.bank_account(request.bank_account_id, request.company_id)
    risk = store.risk(request.id)
    return request.info().model_copy(update={
        "bank_account_status": account.status if account else None,
        "bank_account_hold_until": account.hold_until if account else None,
        "risk_score": risk.score if risk else None,
    })


@router.get("/payment-requests")
def list_payment_requests(user: UserDep, store: StoreDep,
                          status_: str | None = Query(None, alias="status")) -> list[PaymentRow]:
    """The company's payment requests, newest first. status = an InvoiceStatus value (PENDING_APPROVAL, ...)."""
    wanted = status_.strip().upper() if status_ else None
    requests = [p for p in sorted(store.company_requests(user.company_id), key=lambda p: p.created_at, reverse=True)
                if wanted is None or p.status.value == wanted]
    # a handful of reads for the whole list, not five per row (each read is ~6 round trips to Neon)
    vendors = {v.id: v for v in store.company_vendors(user.company_id)}
    users = {u.id: u for u in store.company_users(user.company_id)}
    ids = [p.id for p in requests]
    risks, results = store.risks_for(ids), store.approval_results_for(ids)
    return [PaymentRow(request=p, vendor=vendors.get(p.vendor_id), created_by=users.get(p.creator_id),
                       risk=risks.get(p.id), approval=_approval_state_from(p, results.get(p.id), risks.get(p.id)))
            for p in requests]


def _risk_from_score(score: float) -> RiskScore:
    level = RiskLevel.HIGH if score >= RISK_HIGH else RiskLevel.MEDIUM if score >= RISK_MEDIUM else RiskLevel.LOW
    return RiskScore(score=score, level=level, model_version="gateway")


@router.post("/payments/propose", status_code=status.HTTP_201_CREATED)
def propose_payment(action: ProposedAction, user: UserDep, store: StoreDep, gateway: GatewayDep) -> ProposalOut:
    """The assistant's proposal (or the screen's "send for approval") becomes a real payment request.

    The user, role and company come from the session. The gateway decides: BLOCK -> 403 with its reasons, nothing
    is stored; PENDING_APPROVAL (or ALLOW) -> a PaymentRecord awaiting approval, paid to the vendor's VERIFIED account
    (never an account from the proposal or the invoice)."""
    if action.tool != ToolName.CREATE_PAYMENT_REQUEST:
        raise HTTPException(422, [f"{action.tool.value} cannot be proposed here"])
    try:
        params = CreatePaymentParams.model_validate(action.params)
    except ValidationError as e:
        raise HTTPException(422,
                            [f"invalid parameters: {e.error_count()} error(s)"]) from None

    invoice = store.invoice(params.invoice_id, user.company_id)
    if invoice is None:
        raise _not_found("invoice")
    if (claim := store.claim_for_invoice(user.company_id, invoice.id)) is not None:
        if claim.employee_id == user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, ["you cannot request payment of your own expense claim"])
        if params.vendor_id != store.employee_vendor(user.company_id, claim.employee_id):
            raise HTTPException(status.HTTP_409_CONFLICT, ["an expense claim is paid only to the employee's account"])
    if invoice.vendor_id != params.vendor_id:
        raise HTTPException(status.HTTP_409_CONFLICT, ["the invoice belongs to another vendor"])
    if invoice.status in NOT_PAYABLE:
        raise HTTPException(status.HTTP_409_CONFLICT, [f"invoice is {invoice.status.value}: it cannot be paid now"])
    if any(p.invoice_id == invoice.id and p.status in ACTIVE_REQUEST for p in store.company_requests(user.company_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, ["this invoice already has a payment request"])
    if invoice.fields is not None and params.currency != invoice.fields.currency:
        # 10,000 USD proposed as 10,000 EGP would pass the amount check and the one-approver limit
        raise HTTPException(status.HTTP_409_CONFLICT,
                            [f"currency {params.currency} is not the invoice currency {invoice.fields.currency}"])
    if invoice.fields is not None and params.amount > invoice.fields.amount:
        raise HTTPException(status.HTTP_409_CONFLICT, ["amount is above the invoice total"])
    verified = [a for a in store.vendor_accounts(params.vendor_id, user.company_id)
                if a.status == BankAccountStatus.VERIFIED]
    if not verified:
        raise HTTPException(status.HTTP_409_CONFLICT, ["the vendor has no verified bank account"])

    # request_id is unique per request: the gateway refuses a reused id with a different payload (replay protection)
    req = AuthorizeRequest(user_id=user.id, role=user.role, company_id=user.company_id, action=action,
                           request_id=str(uuid.uuid4()))
    decision = gateway.authorize(req)
    if decision.decision == Decision.BLOCK:
        raise HTTPException(status.HTTP_403_FORBIDDEN, decision.reasons or ["the gateway blocked this payment"])

    try:
        record = store.add_payment_request(
            company_id=user.company_id, creator_id=user.id, invoice_id=invoice.id, vendor_id=params.vendor_id,
            bank_account_id=verified[0].id, amount=params.amount, currency=params.currency,
            status=InvoiceStatus.PENDING_APPROVAL, created_at=datetime.now(UTC).replace(microsecond=0),
            note=action.rationale[:500])
    except DuplicateRecord:  # a request made at the same moment won (database index, migration 0006)
        raise HTTPException(status.HTTP_409_CONFLICT, ["this invoice already has a payment request"]) from None
    if decision.risk_score is not None:
        store.set_risk(record.id, _risk_from_score(decision.risk_score))
    store.update_invoice(invoice.id, status=InvoiceStatus.PENDING_APPROVAL)
    if decision.required_approvers >= 2:
        risk = store.risk(record.id)
        notify.send("hold", user.company_id, payment_request_id=record.id,
                    reasons=notify.hold_codes(decision.reasons, risk.rule_hits if risk else None))
    return ProposalOut(decision=decision, payment_request=_payment_view(record, store))


@router.get("/payment-requests/{request_id}")
def get_payment_request(request_id: int, user: UserDep, store: StoreDep) -> PaymentRequestView:
    request = store.payment_request(request_id, user.company_id)
    if request is None:
        raise _not_found("payment request")
    return _payment_view(request, store)


@router.post("/payment-requests/{request_id}/approvals", status_code=status.HTTP_201_CREATED)
def decide_payment_request(
    request_id: int, body: ApprovalIn, user: UserDep, store: StoreDep, gateway: GatewayDep
) -> PaymentRequestView:
    request = store.payment_request(request_id, user.company_id)
    if request is None:
        raise _not_found("payment request")
    if user.role not in APPROVER_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["your role cannot approve payments"])
    if _claimant(store, user, request.invoice_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["you cannot approve your own expense claim"])
    if request.status != InvoiceStatus.PENDING_APPROVAL:
        raise HTTPException(status.HTTP_409_CONFLICT, ["request is not awaiting approval"])
    _verified_account(store, request)

    # Role and company come from the session, never from the request body.
    approval = ApprovalRequest(payment_request_id=request.id, approver_id=user.id, approve=body.approved,
                               comment=body.comment, approver_role=user.role, company_id=user.company_id)
    try:
        result = gateway.submit_approval(approval)
    except ApprovalRefused as refused:
        raise HTTPException(refused.status_code, refused.reasons) from None
    except GatewayUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, ["gateway unavailable: nothing was approved"]) from None

    store.record_approval(user.id, body.approved, result)
    if result.status == ApprovalStatus.PENDING_APPROVAL and 0 < result.approvals_received < result.approvals_required:
        notify.send("needs_second_approval", user.company_id, payment_request_id=request.id,
                    reasons=["ONE_OF_TWO_APPROVALS"])
    # APPROVED keeps PENDING_APPROVAL: execute-check only allows a payment in that status.
    if result.status == ApprovalStatus.REJECTED:
        store.set_request_status(request.id, InvoiceStatus.REJECTED)
        invoice = store.invoice(request.invoice_id, user.company_id)
        if invoice is not None and invoice.status == InvoiceStatus.PENDING_APPROVAL:
            store.update_invoice(invoice.id, status=InvoiceStatus.REJECTED)
    return _payment_view(store.payment_request_by_id(request.id), store)


@router.post("/payment-requests/{request_id}/execute")
def execute_payment_request(request_id: int, user: UserDep, store: StoreDep, gateway: GatewayDep) -> ExecutionView:
    """Simulated payment. Runs only when the gateway's execute-check says allowed, right before paying."""
    request = store.payment_request(request_id, user.company_id)
    if request is None:
        raise _not_found("payment request")
    if user.role not in EXECUTOR_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["your role cannot execute payments"])
    if _claimant(store, user, request.invoice_id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["you cannot pay out your own expense claim"])
    if request.status != InvoiceStatus.PENDING_APPROVAL:
        raise HTTPException(status.HTTP_409_CONFLICT, [f"request is {request.status.value}, not awaiting execution"])
    _verified_account(store, request)

    check = ExecuteCheckRequest(payment_request_id=request.id, requested_by=user.id, company_id=user.company_id)
    try:
        result = gateway.execute_check(check)
    except ApprovalRefused as refused:
        raise HTTPException(refused.status_code, refused.reasons) from None
    except GatewayUnavailable:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, ["gateway unavailable: nothing was paid"]) from None
    if not result.allowed:
        notify.send("block", user.company_id, payment_request_id=request.id, reasons=notify.block_codes(result.reasons))
        raise HTTPException(status.HTTP_409_CONFLICT, result.reasons or ["gateway did not allow execution"])

    try:
        paid = store.mark_paid(request.id)  # re-checks the status under a lock: two executes never both pay
    except PaymentStateConflict:
        raise HTTPException(status.HTTP_409_CONFLICT, ["request was already paid or changed: nothing was paid"]) from None
    invoice = store.invoice(paid.invoice_id, user.company_id)
    if invoice is not None:
        store.update_invoice(invoice.id, status=InvoiceStatus.PAID_SIMULATED)
    return ExecutionView(request=paid, executed=True)


# ------------------------------------------------------------------------------------------- bank file (CSV)

CSV_COLUMNS = ["reference", "payment_request_id", "vendor", "bank", "iban", "amount", "currency", "invoice_number",
               "status", "paid_at"]


def _csv_cell(value):
    """Vendor names and invoice numbers come from uploaded invoices. A cell starting with = + - @ (or tab / CR) runs as
    a formula in Excel, so it gets a leading apostrophe and is shown as plain text (OWASP CSV injection)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@router.get("/payments/export.csv")
def export_payments(user: FinanceDep, store: StoreDep, gateway: GatewayDep,
                    status_: str = Query("paid", alias="status", pattern="^(paid|approved)$")) -> StreamingResponse:
    """The bank file: paid requests (status=paid) or approved requests waiting to be paid (status=approved), with
    the vendor's VERIFIED IBAN. Accountant and Admin only. Recorded in the audit log first; if the log cannot be
    written, nothing is exported."""
    rows = []
    for p in sorted(store.company_requests(user.company_id), key=lambda p: p.id):
        if status_ == "paid" and p.status != InvoiceStatus.PAID_SIMULATED:
            continue
        if status_ == "approved":
            approval = store.approval_result(p.id)
            if p.status != InvoiceStatus.PENDING_APPROVAL or approval is None \
                    or approval.status != ApprovalStatus.APPROVED:
                continue
        account = store.bank_account(p.bank_account_id, p.company_id)
        if account is None or account.vendor_id != p.vendor_id:
            continue  # never export a destination that is not the vendor's own account
        vendor = store.vendor(p.vendor_id, p.company_id)
        invoice = store.invoice(p.invoice_id, p.company_id)
        rows.append({
            "reference": f"PR-{p.id:04d}", "payment_request_id": p.id, "vendor": vendor.name if vendor else "",
            "bank": account.bank_name, "iban": account.iban, "amount": f"{p.amount:.2f}", "currency": p.currency,
            "invoice_number": invoice.fields.invoice_no if invoice and invoice.fields else f"INV-{p.invoice_id}",
            "status": p.status.value, "paid_at": p.paid_at.isoformat() if p.paid_at else "",
        })

    total = sum((Decimal(r["amount"]) for r in rows), Decimal("0"))
    record_event(gateway, user, "payments_export", f"{len(rows)} payment(s) exported",
                 {"status": status_, "count": len(rows), "total": f"{total:.2f}",
                  "payment_request_ids": [r["payment_request_id"] for r in rows][:200]}, required=True)

    buffer = io.StringIO()
    buffer.write("﻿")  # BOM: Excel opens Arabic vendor names correctly
    writer = csv.DictWriter(buffer, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    writer.writerows({k: _csv_cell(v) for k, v in row.items()} for row in rows)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    return StreamingResponse(iter([buffer.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="securefin-{status_}-{stamp}.csv"'})


# ------------------------------------------------------------------------------------------- vendors (read)

@router.get("/vendors/{vendor_id}/bank-change")
def bank_change(vendor_id: int, user: UserDep, store: StoreDep) -> BankChangeView:
    return bank_change_view(store, vendor_id, user.company_id)


def bank_change_view(store: DataStore, vendor_id: int, company_id: int) -> BankChangeView:
    vendor = store.vendor(vendor_id, company_id)
    if vendor is None:
        raise _not_found("vendor")
    accounts = store.vendor_accounts(vendor_id, company_id)
    current = next((a for a in accounts if a.status == BankAccountStatus.VERIFIED), None)
    proposed = next((a for a in accounts if a.status == BankAccountStatus.ON_HOLD), None)
    return BankChangeView(
        vendor=vendor,
        current=_account_view(store, current) if current else None,
        proposed=_account_view(store, proposed) if proposed else None,
        requested_by=store.bank_change_requester(vendor_id),
    )
