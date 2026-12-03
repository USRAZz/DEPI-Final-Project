"""Expense reimbursement from a receipt photo (Beta; owners Karim + Yousra).

    GET  /me/reimbursement-account                   my payee and its bank account (status, hold)
    POST /me/reimbursement-account   {bank_name, iban} set or change it: ON_HOLD, a second person confirms it
    POST /reimbursements             file + note       any signed-in employee: a receipt I paid myself
    GET  /reimbursements                               Accountant / Approver / Admin: all; others: their own

No new way to move money. The receipt is read by the same reader and checks as any invoice, and the employee is
paid back through the normal path: a payment request (gateway), approvals (signed), execute-check. The employee's
bank account is a vendor record, so it gets the same 48-hour hold and second-person confirmation as any vendor.
The employee can never review, request payment of, approve or execute their own claim (checked in routes.py and
invoices.py, on top of the gateway's maker-checker).
"""
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict
from securefin_contracts import BankAccountStatus, InvoiceSource, Role, User

from .deps import GatewayDep, StoreDep, UserDep
from .invoices import ALLOWED, MAX_BYTES, Uploader, _view, ingest
from .models import Claim
from .routes import bank_change_view, record_event
from .schemas import BankChangeView, InvoiceView
from .store import DataStore, DuplicateRecord
from .vendors import BankAccountIn, _iban, hold_hours

router = APIRouter(tags=["reimbursements"])
SEE_ALL = {Role.ADMIN, Role.ACCOUNTANT, Role.APPROVER}


class Person(BaseModel):
    id: int
    full_name: str


class ClaimView(BaseModel):
    claim: Claim
    employee: Person
    invoice: InvoiceView
    payment_status: str | None = None  # the latest payment request for it, when there is one


class PayeeView(BaseModel):
    model_config = ConfigDict(extra="forbid")
    vendor_id: int | None = None
    account: BankChangeView | None = None


def own_claim(store: DataStore, user: User, invoice_id: int) -> bool:
    """The signed-in user is the employee this invoice reimburses."""
    claim = store.claim_for_invoice(user.company_id, invoice_id)
    return claim is not None and claim.employee_id == user.id


def _claim_view(store: DataStore, claim: Claim) -> ClaimView:
    invoice = store.invoice(claim.invoice_id, claim.company_id)
    employee = store.user(claim.employee_id)
    requests = sorted((p for p in store.company_requests(claim.company_id) if p.invoice_id == claim.invoice_id),
                      key=lambda p: p.id)
    return ClaimView(claim=claim, employee=Person(id=claim.employee_id,
                                                  full_name=employee.full_name if employee else "?"),
                     invoice=_view(store, invoice), payment_status=requests[-1].status.value if requests else None)


@router.get("/me/reimbursement-account")
def my_payee(user: UserDep, store: StoreDep) -> PayeeView:
    vendor_id = store.employee_vendor(user.company_id, user.id)
    if vendor_id is None:
        return PayeeView()
    return PayeeView(vendor_id=vendor_id, account=bank_change_view(store, vendor_id, user.company_id))


@router.post("/me/reimbursement-account", status_code=status.HTTP_201_CREATED)
def set_my_payee(body: BankAccountIn, user: UserDep, store: StoreDep, gateway: GatewayDep) -> PayeeView:
    iban = _iban(body.iban)
    vendor_id = store.employee_vendor(user.company_id, user.id)
    if vendor_id is None:
        vendor_id = store.add_vendor(user.company_id, f"{user.full_name} (employee)").id
        store.link_employee_vendor(user.company_id, user.id, vendor_id)
        record_event(gateway, user, "vendor_create", "created", {"vendor_id": vendor_id, "employee_payee": True})
        # claims sent before the account existed are now paid to it
        for claim in store.company_claims(user.company_id):
            invoice = store.invoice(claim.invoice_id, user.company_id)
            if claim.employee_id == user.id and invoice is not None and invoice.vendor_id is None:
                store.update_invoice(invoice.id, vendor_id=vendor_id, extraction_issues=[
                    c for c in invoice.extraction_issues if c != "NO_REIMBURSEMENT_ACCOUNT"])
    accounts = store.vendor_accounts(vendor_id, user.company_id)
    if any(a.status == BankAccountStatus.ON_HOLD for a in accounts):
        raise HTTPException(status.HTTP_409_CONFLICT, ["a bank account change is already waiting for confirmation"])
    if any(a.iban == iban and a.status == BankAccountStatus.VERIFIED for a in accounts):
        raise HTTPException(status.HTTP_409_CONFLICT, ["this is already your verified account"])
    store.add_bank_account(user.company_id, vendor_id, body.bank_name, iban, user.id,
                           datetime.now(UTC) + timedelta(hours=hold_hours()))
    record_event(gateway, user, "bank_change_request", "on_hold",
                 {"vendor_id": vendor_id, "iban_last4": iban[-4:], "hold_hours": hold_hours(), "employee_payee": True})
    return PayeeView(vendor_id=vendor_id, account=bank_change_view(store, vendor_id, user.company_id))


@router.post("/reimbursements", status_code=status.HTTP_201_CREATED)
def submit_claim(user: UserDep, store: StoreDep, gateway: GatewayDep, file: Annotated[UploadFile, File()],
                 note: Annotated[str, Form(max_length=500)] = "") -> ClaimView:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"allowed types: {sorted(ALLOWED)}")
    body = file.file.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "file larger than 10 MB")
    if not body:
        raise HTTPException(422, "the file is empty")
    caller = Uploader(company_id=user.company_id, user=user, source=InvoiceSource.UPLOAD)
    invoice = ingest(store, gateway, caller, body, suffix, file.content_type, reimbursement=True,
                     payee_vendor_id=store.employee_vendor(user.company_id, user.id))
    try:
        claim = store.add_claim(user.company_id, invoice.id, user.id, note.strip())
    except DuplicateRecord:
        raise HTTPException(status.HTTP_409_CONFLICT, ["this receipt was already claimed"]) from None
    return _claim_view(store, claim)


@router.get("/reimbursements")
def list_claims(user: UserDep, store: StoreDep, mine: bool = False) -> list[ClaimView]:
    claims = store.company_claims(user.company_id)
    if mine or user.role not in SEE_ALL:
        claims = [c for c in claims if c.employee_id == user.id]
    return [_claim_view(store, c) for c in claims]

