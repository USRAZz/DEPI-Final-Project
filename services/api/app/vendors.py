"""Vendor directory and bank-account changes (PDF item 9).

    GET  /vendors                               directory: accounts (IBAN masked in the screens), invoices, paid total
    POST /vendors                               {name, tax_id?, bank_name?, iban?}  Accountant / Admin
    POST /vendors/{id}/bank-accounts            {bank_name, iban, reason?}           Accountant / Admin -> on hold
    POST /vendors/{id}/bank-change/confirm      {checks: {...}}                      Approver / Admin, not the requester
    POST /vendors/{id}/bank-change/reject       {reason?}                            Approver / Admin

A new or changed account is never payable at once: it is ON_HOLD for change_hold_hours (policies/defaults.yaml, 48 h)
and a second person must confirm it out of band (call the known number, ...). Confirming makes it the vendor's only
VERIFIED account; the old one is retired (rejected), so requests created for it must be proposed again.
"""
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from securefin_contracts import BankAccountStatus, InvoiceStatus, Money, Vendor
from securefin_contracts.common import _normalize_eg_iban

from . import notify
from .deps import ApproverDep, FinanceDep, GatewayDep, StoreDep, UserDep
from .routes import _account_view, bank_change_view, record_event
from .schemas import BankChangeView, VendorView
from .store import DataStore, DuplicateRecord

router = APIRouter()

CHECKS = ("calledKnownNumber", "voiceConfirmed", "bankLetter")


def hold_hours() -> int:
    try:
        return int(os.environ.get("VENDOR_CHANGE_HOLD_HOURS", "48"))
    except ValueError:
        return 48


def _iban(value: str) -> str:
    try:
        return _normalize_eg_iban(value)
    except ValueError as e:
        raise HTTPException(422, [str(e)]) from None


def _refuse_another_vendors_iban(store: DataStore, company_id: int, iban: str, vendor_id: int | None = None) -> None:
    """One bank account belongs to one vendor. An IBAN that another vendor already has (verified or waiting) is the
    classic sign of a ghost vendor or a diverted payment, so it is refused here, not left for the reviewer to spot."""
    for other in store.company_vendors(company_id):
        if other.id == vendor_id:
            continue
        if any(a.iban == iban and a.status in (BankAccountStatus.VERIFIED, BankAccountStatus.ON_HOLD)
               for a in store.vendor_accounts(other.id, company_id)):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                [f"this IBAN is already the bank account of another vendor (#{other.id})"])


def _vendor_view(store: DataStore, vendor: Vendor) -> VendorView:
    accounts = store.vendor_accounts(vendor.id, vendor.company_id)
    requests = [p for p in store.company_requests(vendor.company_id) if p.vendor_id == vendor.id]
    paid = sum((p.amount for p in requests if p.status == InvoiceStatus.PAID_SIMULATED and p.currency == "EGP"),
               Decimal("0"))
    invoices = sum(1 for i in store.company_invoices(vendor.company_id) if i.vendor_id == vendor.id)
    return VendorView(vendor=vendor, accounts=[_account_view(store, a) for a in accounts],
                      pending_change=any(a.status == BankAccountStatus.ON_HOLD for a in accounts),
                      invoices=invoices, paid_total=Money(amount=paid.quantize(Decimal("0.01"))))


@router.get("/vendors")
def list_vendors(user: UserDep, store: StoreDep) -> list[VendorView]:
    return [_vendor_view(store, v) for v in store.company_vendors(user.company_id)]


@router.get("/vendors/{vendor_id}")
def get_vendor(vendor_id: int, user: UserDep, store: StoreDep) -> VendorView:
    vendor = store.vendor(vendor_id, user.company_id)
    if vendor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "vendor not found")
    return _vendor_view(store, vendor)


class VendorIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=2, max_length=200)
    tax_id: str | None = Field(default=None, max_length=20)
    bank_name: str | None = Field(default=None, min_length=2, max_length=120)
    iban: str | None = Field(default=None, max_length=40)


@router.post("/vendors", status_code=status.HTTP_201_CREATED)
def create_vendor(body: VendorIn, user: FinanceDep, store: StoreDep, gateway: GatewayDep) -> VendorView:
    if any(v.name.lower() == body.name.lower() for v in store.company_vendors(user.company_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, ["a vendor with this name exists"])
    if bool(body.iban) != bool(body.bank_name):
        raise HTTPException(422, ["give both the bank and the IBAN, or neither"])
    iban = _iban(body.iban) if body.iban else None
    if iban:
        _refuse_another_vendors_iban(store, user.company_id, iban)
    vendor = store.add_vendor(user.company_id, body.name, body.tax_id)
    if iban:
        # even the first account waits out the hold and needs a second person
        hold_until = datetime.now(UTC) + timedelta(hours=hold_hours())
        store.add_bank_account(user.company_id, vendor.id, body.bank_name, iban, user.id, hold_until)
        notify.send("bank_change_pending", user.company_id, vendor_id=vendor.id, reasons=["NEW_BANK_ACCOUNT_ON_HOLD"],
                    expires_at=hold_until)
    record_event(gateway, user, "vendor_create", "created", {"vendor_id": vendor.id, "with_account": bool(iban)})
    return _vendor_view(store, vendor)


class BankAccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    bank_name: str = Field(min_length=2, max_length=120)
    iban: str = Field(max_length=40)
    reason: str = Field(default="", max_length=500)


@router.post("/vendors/{vendor_id}/bank-accounts", status_code=status.HTTP_201_CREATED)
def request_bank_change(vendor_id: int, body: BankAccountIn, user: FinanceDep, store: StoreDep,
                        gateway: GatewayDep) -> BankChangeView:
    vendor = store.vendor(vendor_id, user.company_id)
    if vendor is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "vendor not found")
    iban = _iban(body.iban)
    accounts = store.vendor_accounts(vendor_id, user.company_id)
    if any(a.status == BankAccountStatus.ON_HOLD for a in accounts):
        raise HTTPException(status.HTTP_409_CONFLICT, ["a bank change for this vendor is already waiting"])
    if any(a.iban == iban and a.status == BankAccountStatus.VERIFIED for a in accounts):
        raise HTTPException(status.HTTP_409_CONFLICT, ["this is already the vendor's verified account"])
    _refuse_another_vendors_iban(store, user.company_id, iban, vendor_id)
    # audit first and required: a bank change that cannot be recorded does not happen (fail closed)
    record_event(gateway, user, "bank_change_request", "on_hold",
                 {"vendor_id": vendor_id, "iban_last4": iban[-4:], "hold_hours": hold_hours()}, required=True)
    hold_until = datetime.now(UTC) + timedelta(hours=hold_hours())
    try:
        store.add_bank_account(user.company_id, vendor_id, body.bank_name, iban, user.id, hold_until)
    except DuplicateRecord:  # a request made at the same moment won (database index, migration 0006)
        raise HTTPException(status.HTTP_409_CONFLICT, ["a bank change for this vendor is already waiting"]) from None
    notify.send("bank_change_pending", user.company_id, vendor_id=vendor_id, reasons=["NEW_BANK_ACCOUNT_ON_HOLD"],
                expires_at=hold_until)
    return bank_change_view(store, vendor_id, user.company_id)


class ConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checks: dict[str, bool] = Field(default_factory=dict)
    comment: str = Field(default="", max_length=500)


def _held(store: DataStore, vendor_id: int, company_id: int):
    if store.vendor(vendor_id, company_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "vendor not found")
    accounts = store.vendor_accounts(vendor_id, company_id)
    held = next((a for a in accounts if a.status == BankAccountStatus.ON_HOLD), None)
    if held is None:
        raise HTTPException(status.HTTP_409_CONFLICT, ["no bank change is waiting for this vendor"])
    return held, accounts


@router.post("/vendors/{vendor_id}/bank-change/confirm")
def confirm_bank_change(vendor_id: int, body: ConfirmIn, user: ApproverDep, store: StoreDep,
                        gateway: GatewayDep) -> BankChangeView:
    held, accounts = _held(store, vendor_id, user.company_id)
    requester = store.bank_change_requester(vendor_id)
    if requester is None:
        # without the requester the second-person rule cannot be checked: refuse rather than assume (fail closed)
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            ["who asked for this change is unknown: reject it and ask for the change again"])
    if requester.id == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["a second person must confirm: you asked for this change"])
    if held.hold_until and datetime.now(UTC) < held.hold_until:
        raise HTTPException(status.HTTP_409_CONFLICT, [f"the hold ends at {held.hold_until.isoformat()}"])
    missing = [c for c in CHECKS if not body.checks.get(c)]
    if missing:
        raise HTTPException(422, [f"checks not done: {', '.join(missing)}"])
    record_event(gateway, user, "bank_change_confirm", "verified",
                 {"vendor_id": vendor_id, "account_id": held.id, "requested_by": requester.id}, required=True)
    for old in accounts:
        if old.status == BankAccountStatus.VERIFIED:
            store.set_account_status(old.id, BankAccountStatus.REJECTED)  # retired: one payable account per vendor
    store.verify_account(held.id, user.id)
    return bank_change_view(store, vendor_id, user.company_id)


class RejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(default="", max_length=500)


@router.post("/vendors/{vendor_id}/bank-change/reject")
def reject_bank_change(vendor_id: int, body: RejectIn, user: ApproverDep, store: StoreDep,
                       gateway: GatewayDep) -> BankChangeView:
    held, _ = _held(store, vendor_id, user.company_id)
    record_event(gateway, user, "bank_change_reject", "rejected", {"vendor_id": vendor_id, "account_id": held.id},
                 required=True)
    store.set_account_status(held.id, BankAccountStatus.REJECTED)
    return bank_change_view(store, vendor_id, user.company_id)

