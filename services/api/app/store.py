"""The data store the routes use, and an in-memory implementation with sample data.

DataStore is the interface; Store keeps everything in memory (local runs without a
database, and fast tests) and SqlStore in sql_store.py keeps it in PostgreSQL.
Every company-facing lookup takes the caller's company_id: a record from another
company is "not found", never "forbidden", so its existence does not leak.
"""

import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Protocol, TypeVar

from securefin_contracts import (
    ApprovalResult,
    ApprovalStatus,
    BankAccount,
    BankAccountStatus,
    Company,
    Invoice,
    InvoiceData,
    InvoiceSource,
    InvoiceStatus,
    Language,
    RiskLevel,
    RiskScore,
    Role,
    ShapReason,
    User,
    Vendor,
)

from .models import Claim, PaymentRecord, Subscription
from .passwords import demo_password_hash

T = TypeVar("T")

# Sample record ids, so links and tests survive restarts.
SAHARA, OTHER = 1, 2
ADMIN_USER, APPROVER_USER, ACCOUNTANT_1, ACCOUNTANT_2, VIEWER, OUTSIDER = 1, 2, 3, 4, 5, 6
SAFWA, NOUR, NILE_SUPPLY, PIONEERS = 1, 2, 3, 4
ACC_SAFWA, ACC_NOUR_OLD, ACC_NOUR_NEW, ACC_NILE_SUPPLY, ACC_PIONEERS = 1, 2, 3, 4, 5
INV_0412, INV_0371, INV_0381, INV_0382 = 412, 371, 381, 382
PR_187, PR_188, PR_189, PR_190 = 187, 188, 189, 190
PR_180, PR_181, PR_182 = 180, 181, 182  # paid


def _at(iso: str) -> datetime:
    return datetime.fromisoformat(iso).replace(tzinfo=UTC)


class DuplicateRecord(Exception):  # noqa: N818  (a business outcome)
    """A unique value is already taken (e-mail address, the same invoice file in one company)."""


class PaymentStateConflict(Exception):  # noqa: N818  (a business outcome)
    """The payment request is no longer awaiting execution (for example a second, concurrent execute)."""


@dataclass(frozen=True)
class ApprovalEntry:
    approver_id: int
    approve: bool
    at: datetime


class DataStore(Protocol):
    def user(self, user_id: int) -> User | None: ...
    def vendor(self, vendor_id: int, company_id: int) -> Vendor | None: ...
    def invoice(self, invoice_id: int, company_id: int) -> Invoice | None: ...
    def invoice_by_id(self, invoice_id: int) -> Invoice | None: ...  # trusted internal callers only
    def payment_request(self, request_id: int, company_id: int) -> PaymentRecord | None: ...
    def payment_request_by_id(self, request_id: int) -> PaymentRecord | None: ...  # trusted internal callers only
    def bank_account(self, account_id: int, company_id: int) -> BankAccount | None: ...
    def vendor_accounts(self, vendor_id: int, company_id: int) -> list[BankAccount]: ...
    def times_paid(self, account_id: int) -> int: ...
    def bank_change_requester(self, vendor_id: int) -> User | None: ...
    def pending_requests(self, company_id: int) -> list[PaymentRecord]: ...
    def flagged_invoice_count(self, company_id: int) -> int: ...
    def on_hold_account_count(self, company_id: int) -> int: ...
    def risk(self, request_id: int) -> RiskScore | None: ...
    def approvals(self, request_id: int) -> list[ApprovalEntry]: ...
    def approval_result(self, request_id: int) -> ApprovalResult | None: ...
    # one read for a whole list (a list page asked per row: ~6 round trips each on Neon)
    def risks_for(self, request_ids: list[int]) -> dict[int, RiskScore]: ...
    def approval_results_for(self, request_ids: list[int]) -> dict[int, ApprovalResult]: ...
    def set_request_status(self, request_id: int, status: InvoiceStatus) -> None: ...
    def record_approval(self, approver_id: int, approve: bool, result: ApprovalResult) -> None: ...
    def mark_paid(self, request_id: int) -> PaymentRecord: ...  # raises PaymentStateConflict unless still pending
    def set_account_status(self, account_id: int, status: BankAccountStatus) -> None: ...
    def company_invoices(self, company_id: int) -> list[Invoice]: ...
    def company_requests(self, company_id: int) -> list[PaymentRecord]: ...
    # -- sign-in, companies and users
    def company(self, company_id: int) -> Company | None: ...
    def user_by_email(self, email: str) -> User | None: ...
    def password_hash(self, user_id: int) -> str | None: ...
    def set_password(self, user_id: int, password_hash: str) -> None: ...
    def add_company(self, name: str, tax_id: str | None = None, default_language: Language = Language.AR) -> Company: ...
    def add_user(self, company_id: int, email: str, full_name: str, role: Role, language: Language,
                 password_hash: str | None) -> User: ...  # raises DuplicateRecord for a used e-mail
    def update_user(self, user_id: int, **changes) -> User: ...
    def company_users(self, company_id: int) -> list[User]: ...
    # -- vendors and bank accounts
    def company_vendors(self, company_id: int) -> list[Vendor]: ...
    def add_vendor(self, company_id: int, name: str, tax_id: str | None = None) -> Vendor: ...
    def add_bank_account(self, company_id: int, vendor_id: int, bank_name: str, iban: str, requested_by: int,
                         hold_until: datetime) -> BankAccount: ...  # always ON_HOLD
    def verify_account(self, account_id: int, verified_by: int) -> None: ...
    # -- billing
    def subscription(self, company_id: int) -> Subscription | None: ...
    def set_subscription(self, sub: Subscription) -> None: ...
    # -- expense reimbursement (an employee's payee is a vendor record; a claim points at the receipt's invoice)
    def employee_vendor(self, company_id: int, user_id: int) -> int | None: ...
    def link_employee_vendor(self, company_id: int, user_id: int, vendor_id: int) -> None: ...
    def employee_of_vendor(self, company_id: int, vendor_id: int) -> int | None: ...
    def add_claim(self, company_id: int, invoice_id: int, employee_id: int, note: str) -> Claim: ...
    def company_claims(self, company_id: int) -> list[Claim]: ...
    def claim_for_invoice(self, company_id: int, invoice_id: int) -> Claim | None: ...
    # -- invoices and payment requests
    def invoice_by_sha(self, company_id: int, file_sha256: str) -> Invoice | None: ...
    def invoice_by_number(self, company_id: int, vendor_id: int, invoice_no: str,
                          exclude_id: int | None = None) -> Invoice | None: ...
    def add_invoice(self, **fields) -> Invoice: ...  # raises DuplicateRecord for the same file twice
    def save_invoice_file(self, company_id: int, file_sha256: str, content_type: str, content: bytes) -> None: ...
    def has_invoice_file(self, company_id: int, file_sha256: str) -> bool: ...
    def invoice_file(self, company_id: int, file_sha256: str) -> tuple[str, bytes] | None: ...
    def update_invoice(self, invoice_id: int, **changes) -> Invoice: ...
    def add_payment_request(self, **fields) -> PaymentRecord: ...
    def set_risk(self, request_id: int, risk: RiskScore) -> None: ...


def _next_id(table: dict) -> int:
    return max(table, default=0) + 1


def same_invoice_no(a: str, b: str) -> bool:
    return a.replace(" ", "").upper() == b.replace(" ", "").upper()


@dataclass
class Store:
    companies: dict[int, Company] = field(default_factory=dict)
    files: dict[tuple[int, str], tuple[str, bytes]] = field(default_factory=dict)  # (company, sha256) -> file
    users: dict[int, User] = field(default_factory=dict)
    vendors: dict[int, Vendor] = field(default_factory=dict)
    bank_accounts: dict[int, BankAccount] = field(default_factory=dict)
    paid_counts: dict[int, int] = field(default_factory=dict)
    invoices: dict[int, Invoice] = field(default_factory=dict)
    payment_requests: dict[int, PaymentRecord] = field(default_factory=dict)
    risks: dict[int, RiskScore] = field(default_factory=dict)
    bank_change_requested_by: dict[int, int] = field(default_factory=dict)
    # What the gateway answered, kept for the screens: the gateway has no read endpoint for approvals.
    approval_entries: dict[int, list[ApprovalEntry]] = field(default_factory=dict)
    approval_results: dict[int, ApprovalResult] = field(default_factory=dict)
    passwords: dict[int, str] = field(default_factory=dict)
    employee_payees: dict[tuple[int, int], int] = field(default_factory=dict)  # (company, user) -> vendor
    claims: dict[int, Claim] = field(default_factory=dict)
    subscriptions: dict[int, Subscription] = field(default_factory=dict)
    _pay_lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    # -- reads -----------------------------------------------------------------

    def user(self, user_id: int) -> User | None:
        return self.users.get(user_id)

    def invoice_by_id(self, invoice_id: int) -> Invoice | None:
        return self.invoices.get(invoice_id)

    def payment_request_by_id(self, request_id: int) -> PaymentRecord | None:
        return self.payment_requests.get(request_id)

    def times_paid(self, account_id: int) -> int:
        return self.paid_counts.get(account_id, 0)

    def bank_change_requester(self, vendor_id: int) -> User | None:
        user_id = self.bank_change_requested_by.get(vendor_id)
        return self.users.get(user_id) if user_id is not None else None

    def risk(self, request_id: int) -> RiskScore | None:
        return self.risks.get(request_id)

    def approvals(self, request_id: int) -> list[ApprovalEntry]:
        return list(self.approval_entries.get(request_id, []))

    def approval_result(self, request_id: int) -> ApprovalResult | None:
        return self.approval_results.get(request_id)

    def risks_for(self, request_ids: list[int]) -> dict[int, RiskScore]:
        return {i: self.risks[i] for i in request_ids if i in self.risks}

    def approval_results_for(self, request_ids: list[int]) -> dict[int, ApprovalResult]:
        return {i: self.approval_results[i] for i in request_ids if i in self.approval_results}

    def _scoped(self, table: dict[int, T], item_id: int, company_id: int) -> T | None:
        item = table.get(item_id)
        return item if item is not None and item.company_id == company_id else None

    def vendor(self, vendor_id: int, company_id: int) -> Vendor | None:
        return self._scoped(self.vendors, vendor_id, company_id)

    def invoice(self, invoice_id: int, company_id: int) -> Invoice | None:
        return self._scoped(self.invoices, invoice_id, company_id)

    def payment_request(self, request_id: int, company_id: int) -> PaymentRecord | None:
        return self._scoped(self.payment_requests, request_id, company_id)

    def bank_account(self, account_id: int, company_id: int) -> BankAccount | None:
        return self._scoped(self.bank_accounts, account_id, company_id)

    def vendor_accounts(self, vendor_id: int, company_id: int) -> list[BankAccount]:
        return [a for a in self.bank_accounts.values() if a.vendor_id == vendor_id and a.company_id == company_id]

    def pending_requests(self, company_id: int) -> list[PaymentRecord]:
        return sorted(
            (p for p in self.payment_requests.values()
             if p.company_id == company_id and p.status == InvoiceStatus.PENDING_APPROVAL),
            key=lambda p: p.created_at,
        )

    def flagged_invoice_count(self, company_id: int) -> int:
        return sum(1 for i in self.invoices.values() if i.company_id == company_id and i.status == InvoiceStatus.FLAGGED)

    def on_hold_account_count(self, company_id: int) -> int:
        return sum(1 for a in self.bank_accounts.values()
                   if a.company_id == company_id and a.status == BankAccountStatus.ON_HOLD)

    def set_request_status(self, request_id: int, status: InvoiceStatus) -> None:
        self.payment_requests[request_id] = self.payment_requests[request_id].model_copy(update={"status": status})

    def record_approval(self, approver_id: int, approve: bool, result: ApprovalResult) -> None:
        # On EXPIRED the gateway stores nothing, so the screens must not list this approval either.
        if result.status != ApprovalStatus.EXPIRED:
            self.approval_entries.setdefault(result.payment_request_id, []).append(
                ApprovalEntry(approver_id=approver_id, approve=approve, at=datetime.now(UTC)))
        self.approval_results[result.payment_request_id] = result

    def mark_paid(self, request_id: int) -> PaymentRecord:
        """PAID_SIMULATED, and one more payment to that bank account. Checked and set under one lock, so two
        concurrent executes cannot both pay."""
        with self._pay_lock:
            if self.payment_requests[request_id].status != InvoiceStatus.PENDING_APPROVAL:
                raise PaymentStateConflict(request_id)
            self.payment_requests[request_id] = self.payment_requests[request_id].model_copy(
                update={"status": InvoiceStatus.PAID_SIMULATED, "paid_at": datetime.now(UTC)})
            request = self.payment_requests[request_id]
            self.paid_counts[request.bank_account_id] = self.times_paid(request.bank_account_id) + 1
            return request

    def company_invoices(self, company_id: int) -> list[Invoice]:
        return sorted((i for i in self.invoices.values() if i.company_id == company_id), key=lambda i: i.id)

    def company_requests(self, company_id: int) -> list[PaymentRecord]:
        return sorted((p for p in self.payment_requests.values() if p.company_id == company_id), key=lambda p: p.id)

    def set_account_status(self, account_id: int, status: BankAccountStatus) -> None:
        self.bank_accounts[account_id] = self.bank_accounts[account_id].model_copy(update={"status": status})

    # -- sign-in, companies and users -------------------------------------------

    def company(self, company_id: int) -> Company | None:
        return self.companies.get(company_id)

    def user_by_email(self, email: str) -> User | None:
        wanted = email.strip().lower()
        return next((u for u in self.users.values() if u.email.lower() == wanted), None)

    def password_hash(self, user_id: int) -> str | None:
        return self.passwords.get(user_id)

    def set_password(self, user_id: int, password_hash: str) -> None:
        self.passwords[user_id] = password_hash

    def add_company(self, name: str, tax_id: str | None = None, default_language: Language = Language.AR) -> Company:
        company = Company(id=_next_id(self.companies), name=name, tax_id=tax_id, default_language=default_language,
                          created_at=datetime.now(UTC))
        self.companies[company.id] = company
        return company

    def add_user(self, company_id: int, email: str, full_name: str, role: Role, language: Language,
                 password_hash: str | None) -> User:
        if self.user_by_email(email) is not None:
            raise DuplicateRecord("email")
        user = User(id=_next_id(self.users), company_id=company_id, email=email.strip().lower(), full_name=full_name,
                    role=role, language=language, created_at=datetime.now(UTC))
        self.users[user.id] = user
        if password_hash:
            self.passwords[user.id] = password_hash
        return user

    def update_user(self, user_id: int, **changes) -> User:
        self.users[user_id] = User.model_validate({**self.users[user_id].model_dump(), **changes})
        return self.users[user_id]

    def company_users(self, company_id: int) -> list[User]:
        return sorted((u for u in self.users.values() if u.company_id == company_id), key=lambda u: u.id)

    # -- vendors and bank accounts ----------------------------------------------

    def company_vendors(self, company_id: int) -> list[Vendor]:
        return sorted((v for v in self.vendors.values() if v.company_id == company_id), key=lambda v: v.name.lower())

    def subscription(self, company_id: int) -> Subscription | None:
        return self.subscriptions.get(company_id)

    def set_subscription(self, sub: Subscription) -> None:
        self.subscriptions[sub.company_id] = sub

    def employee_vendor(self, company_id: int, user_id: int) -> int | None:
        return self.employee_payees.get((company_id, user_id))

    def link_employee_vendor(self, company_id: int, user_id: int, vendor_id: int) -> None:
        self.employee_payees[(company_id, user_id)] = vendor_id

    def employee_of_vendor(self, company_id: int, vendor_id: int) -> int | None:
        return next((u for (c, u), v in self.employee_payees.items() if c == company_id and v == vendor_id), None)

    def add_claim(self, company_id: int, invoice_id: int, employee_id: int, note: str) -> Claim:
        if self.claim_for_invoice(company_id, invoice_id) is not None:
            raise DuplicateRecord("invoice_id")
        claim = Claim(id=_next_id(self.claims), company_id=company_id, invoice_id=invoice_id, employee_id=employee_id,
                      note=note, created_at=datetime.now(UTC).replace(microsecond=0))
        self.claims[claim.id] = claim
        return claim

    def company_claims(self, company_id: int) -> list[Claim]:
        return sorted((c for c in self.claims.values() if c.company_id == company_id), key=lambda c: -c.id)

    def claim_for_invoice(self, company_id: int, invoice_id: int) -> Claim | None:
        return next((c for c in self.claims.values() if c.company_id == company_id and c.invoice_id == invoice_id),
                    None)

    def add_vendor(self, company_id: int, name: str, tax_id: str | None = None) -> Vendor:
        vendor = Vendor(id=_next_id(self.vendors), company_id=company_id, name=name, tax_id=tax_id,
                        created_at=datetime.now(UTC))
        self.vendors[vendor.id] = vendor
        return vendor

    def add_bank_account(self, company_id: int, vendor_id: int, bank_name: str, iban: str, requested_by: int,
                         hold_until: datetime) -> BankAccount:
        if any(a.company_id == company_id and a.vendor_id == vendor_id and a.status == BankAccountStatus.ON_HOLD
               for a in self.bank_accounts.values()):
            raise DuplicateRecord("on_hold account")  # same rule as the database index (migration 0006)
        account = BankAccount(id=_next_id(self.bank_accounts), company_id=company_id, vendor_id=vendor_id,
                              bank_name=bank_name, iban=iban, status=BankAccountStatus.ON_HOLD,
                              hold_until=hold_until, created_at=datetime.now(UTC))
        self.bank_accounts[account.id] = account
        self.paid_counts[account.id] = 0
        self.bank_change_requested_by[vendor_id] = requested_by
        return account

    def verify_account(self, account_id: int, verified_by: int) -> None:
        self.bank_accounts[account_id] = self.bank_accounts[account_id].model_copy(
            update={"status": BankAccountStatus.VERIFIED, "verified_by": verified_by})

    # -- invoices and payment requests ------------------------------------------

    def invoice_by_sha(self, company_id: int, file_sha256: str) -> Invoice | None:
        return next((i for i in self.invoices.values()
                     if i.company_id == company_id and i.file_sha256 == file_sha256), None)

    def invoice_by_number(self, company_id: int, vendor_id: int, invoice_no: str,
                          exclude_id: int | None = None) -> Invoice | None:
        return next((i for i in sorted(self.invoices.values(), key=lambda i: i.id)
                     if i.company_id == company_id and i.vendor_id == vendor_id and i.fields is not None
                     and i.id != exclude_id
                     and same_invoice_no(i.fields.invoice_no, invoice_no)), None)

    def save_invoice_file(self, company_id: int, file_sha256: str, content_type: str, content: bytes) -> None:
        self.files.setdefault((company_id, file_sha256), (content_type, content))

    def has_invoice_file(self, company_id: int, file_sha256: str) -> bool:
        return (company_id, file_sha256) in self.files

    def invoice_file(self, company_id: int, file_sha256: str) -> tuple[str, bytes] | None:
        return self.files.get((company_id, file_sha256))

    def add_invoice(self, **fields) -> Invoice:
        if fields.get("file_sha256") and self.invoice_by_sha(fields["company_id"], fields["file_sha256"]):
            raise DuplicateRecord("file_sha256")
        invoice = Invoice(id=_next_id(self.invoices), **fields)
        self.invoices[invoice.id] = invoice
        return invoice

    def update_invoice(self, invoice_id: int, **changes) -> Invoice:
        current = self.invoices[invoice_id]
        self.invoices[invoice_id] = Invoice.model_validate({**current.model_dump(), **changes})
        return self.invoices[invoice_id]

    def add_payment_request(self, **fields) -> PaymentRecord:
        record = PaymentRecord(id=_next_id(self.payment_requests), **fields)
        active = (InvoiceStatus.PENDING_APPROVAL, InvoiceStatus.PAID_SIMULATED)
        if record.status in active and any(p.company_id == record.company_id and p.invoice_id == record.invoice_id
                                           and p.status in active for p in self.payment_requests.values()):
            raise DuplicateRecord("active payment request")  # same rule as the database index (migration 0006)
        self.payment_requests[record.id] = record
        return record

    def set_risk(self, request_id: int, risk: RiskScore) -> None:
        self.risks[request_id] = risk


def _sample_sha(name) -> str:
    """Placeholder hash while the sample data is built; attach_sample_files sets the real file hash."""
    return hashlib.sha256(f"sample-invoice-{name}".encode()).hexdigest()


DEMO_DIR = Path(__file__).with_name("demo_invoices")


@lru_cache(maxsize=1)
def demo_invoices() -> dict[str, dict]:
    """The team's 130 synthetic invoices, as rendered for the demo (data/scripts/generate_demo_invoices.py)."""
    rows = json.loads((DEMO_DIR / "manifest.json").read_text(encoding="utf-8"))["records"]
    return {row["id"]: row for row in rows}


def vendor_display_name(row: dict) -> str:
    """Arabic / English, as the bilingual invoices print it: Arabic, English and mixed invoices all match it."""
    return f"{row['vendor_name_ar']} / {row['vendor_name_en']}"


# How well the reader does on each scan quality of the varied sets (clean, moderate, hard).
OCR_CONFIDENCE = {"clean": 0.97, "moderate": 0.88, "hard": 0.61}


def _fields(row: dict, iban_confidence: float = 0.96) -> InvoiceData:
    scale = OCR_CONFIDENCE[row.get("quality_tier", "clean")] / OCR_CONFIDENCE["clean"]
    confidence = {"vendor": 0.98, "invoice_no": 0.97, "date": 0.95, "amount": 0.97, "iban": iban_confidence}
    return InvoiceData(
        vendor=vendor_display_name(row), invoice_no=row["invoice_number"], date=row["invoice_date"],
        amount=Decimal(str(row["total_egp"])).quantize(Decimal("0.01")), currency="EGP", iban=row["invoice_iban"],
        field_confidence={k: round(v * scale, 2) for k, v in confidence.items()},
    )


def _amount(row: dict) -> str:
    return f"{Decimal(str(row['total_egp'])):.2f}"


# Which demo invoice each sample record is (manifest id). Sample invoices without one get a rendered PDF.
DEMO_FILES: dict[int, str] = {INV_0371: "INV-037", INV_0412: "INV-038", 415: "INV-028", 416: "INV-041",
                              417: "INV-043", INV_0381: "INV-031", INV_0382: "INV-003"}
# The sample vendors, by the manifest's vendor_index: the duplicate story (Safwa), the bank change on hold
# (Al Nour), a routine supplier (Nile Supply) and the high-value one (Pioneers).
SAMPLE_VENDORS = {SAFWA: 6, NOUR: 7, NILE_SUPPLY: 0, PIONEERS: 2}


def _vendor_row(vendor_index: int) -> dict:
    return next(r for r in demo_invoices().values() if r["vendor_index"] == vendor_index
                and r["expected_label"] != "duplicate")


def seeded_store() -> Store:
    s = Store()
    created = _at("2026-06-15T09:00:00")
    demo = demo_invoices()

    for cid, name in [(SAHARA, "القافلة للتجارة والتوريدات / Qafila Trading"), (OTHER, "Other Test Co.")]:
        s.companies[cid] = Company(id=cid, name=name, created_at=created)

    # No personal names: every sample account is named after its job.
    for uid, company, key, name, role in [
        (ADMIN_USER, SAHARA, "admin", "Admin", Role.ADMIN),
        (APPROVER_USER, SAHARA, "approver", "Approver", Role.APPROVER),
        (ACCOUNTANT_1, SAHARA, "accountant1", "Accountant 1", Role.ACCOUNTANT),
        (ACCOUNTANT_2, SAHARA, "accountant2", "Accountant 2", Role.ACCOUNTANT),
        (VIEWER, SAHARA, "viewer", "Viewer", Role.VIEWER),
        (OUTSIDER, OTHER, "outsider", "Outside Admin", Role.ADMIN),
    ]:
        s.users[uid] = User(id=uid, company_id=company, email=f"{key}@example.com",
                            full_name=name, role=role, created_at=created)
        s.passwords[uid] = demo_password_hash()  # passwords.DEMO_PASSWORD, sample users only

    for vid, vendor_index in SAMPLE_VENDORS.items():
        row = _vendor_row(vendor_index)
        s.vendors[vid] = Vendor(id=vid, company_id=SAHARA, name=vendor_display_name(row), tax_id=row["tax_id"],
                                created_at=created)

    # Fake IBANs with valid check digits, the ones the demo invoices print.
    def add_account(aid: int, vendor: int, bank: str, iban: str, status: BankAccountStatus,
                    paid: int, hold_until: datetime | None = None) -> None:
        s.bank_accounts[aid] = BankAccount(id=aid, company_id=SAHARA, vendor_id=vendor, bank_name=bank,
                                           iban=iban, status=status, hold_until=hold_until, created_at=created)
        s.paid_counts[aid] = paid

    for aid, vid, paid in [(ACC_SAFWA, SAFWA, 9), (ACC_NOUR_OLD, NOUR, 14), (ACC_NILE_SUPPLY, NILE_SUPPLY, 22),
                           (ACC_PIONEERS, PIONEERS, 5)]:
        row = _vendor_row(SAMPLE_VENDORS[vid])
        add_account(aid, vid, row["vendor_bank"], row["vendor_master_iban"], BankAccountStatus.VERIFIED, paid)
    # Al Nour's invoice SF-1048 asks to be paid into an account nobody has seen before: on hold, not payable.
    add_account(ACC_NOUR_NEW, NOUR, "Banque du Caire", demo["INV-048"]["invoice_iban"], BankAccountStatus.ON_HOLD, 0,
                hold_until=_at("2026-11-04T19:15:00"))
    s.bank_change_requested_by[NOUR] = ACCOUNTANT_2

    # Every invoice a sample record points to exists, so the same data loads into PostgreSQL
    # with its foreign keys: 371 is the earlier, paid invoice (SF-1037) that 412 repeats.
    def add_invoice(inv_id: int, vendor: int, status: InvoiceStatus, by: int, created_at: datetime,
                    **extra) -> None:
        row = demo[DEMO_FILES[inv_id]]
        s.invoices[inv_id] = Invoice(
            id=inv_id, company_id=SAHARA, vendor_id=vendor, source=InvoiceSource.UPLOAD, status=status,
            file_key=f"invoices/sample/{inv_id:04d}.pdf", file_sha256=_sample_sha(inv_id), uploaded_by=by,
            created_at=created_at, fields=_fields(row), **extra,
        )

    add_invoice(INV_0371, SAFWA, InvoiceStatus.PAID_SIMULATED, ACCOUNTANT_1, _at("2026-10-21T09:00:00"),
                category="materials")
    add_invoice(415, NOUR, InvoiceStatus.VALIDATED, ACCOUNTANT_1, _at("2026-11-02T09:00:00"))
    add_invoice(416, NILE_SUPPLY, InvoiceStatus.VALIDATED, ACCOUNTANT_1, _at("2026-11-02T09:00:00"))
    add_invoice(417, PIONEERS, InvoiceStatus.VALIDATED, ACCOUNTANT_1, _at("2026-11-08T09:00:00"))
    add_invoice(INV_0412, SAFWA, InvoiceStatus.FLAGGED, ACCOUNTANT_1, _at("2026-11-02T09:10:00"),
                duplicate_of=INV_0371, category="materials")
    s.invoices[INV_0412].fields.field_confidence["iban"] = 0.72

    # Dated relative to start-up: the gateway voids approvals on a request older than its expiry
    # window (72 h by default), so fixed dates would make every sample request expired.
    now = datetime.now(UTC).replace(microsecond=0)

    def add_request(rid: int, vendor: int, account: int, invoice: int, by: int, hours_ago: int) -> None:
        s.payment_requests[rid] = PaymentRecord(
            id=rid, company_id=SAHARA, vendor_id=vendor, bank_account_id=account, invoice_id=invoice,
            amount=s.invoices[invoice].fields.amount, currency="EGP", status=InvoiceStatus.PENDING_APPROVAL,
            creator_id=by, created_at=now - timedelta(hours=hours_ago),
        )

    add_request(PR_187, SAFWA, ACC_SAFWA, INV_0412, ACCOUNTANT_1, hours_ago=6)  # the duplicate: 7,047.48
    add_request(PR_188, NOUR, ACC_NOUR_OLD, 415, ACCOUNTANT_1, hours_ago=5)  # 5,641.86, the old, verified account
    add_request(PR_189, NILE_SUPPLY, ACC_NILE_SUPPLY, 416, ACCOUNTANT_2, hours_ago=3)  # 7,672.20, routine
    add_request(PR_190, PIONEERS, ACC_PIONEERS, 417, ADMIN_USER, hours_ago=2)  # 116,280.00: two approvers

    # Paid sample payments, so the dashboard and the bank file have real rows: invoice 371 (October, the one 412
    # repeats) and two paid this month (dated inside the current month, whatever day the api starts).
    month_start = now.replace(day=1, hour=0, minute=0, second=0)
    for rid, inv_id, vendor, account, paid_at in [
        (PR_180, INV_0371, SAFWA, ACC_SAFWA, _at("2026-10-27T11:00:00")),
        (PR_181, INV_0381, NILE_SUPPLY, ACC_NILE_SUPPLY, max(now - timedelta(hours=30), month_start)),
        (PR_182, INV_0382, PIONEERS, ACC_PIONEERS, max(now - timedelta(hours=8), month_start)),
    ]:
        if inv_id not in s.invoices:
            add_invoice(inv_id, vendor, InvoiceStatus.PAID_SIMULATED, ACCOUNTANT_1, paid_at - timedelta(days=2))
        s.payment_requests[rid] = PaymentRecord(
            id=rid, company_id=SAHARA, vendor_id=vendor, bank_account_id=account, invoice_id=inv_id,
            amount=s.invoices[inv_id].fields.amount, currency="EGP", status=InvoiceStatus.PAID_SIMULATED,
            creator_id=ACCOUNTANT_1, created_at=paid_at - timedelta(hours=20), paid_at=paid_at,
        )

    s.risks[PR_187] = RiskScore(
        score=72, level=RiskLevel.HIGH, model_version="rules-0.1",
        rule_hits=["DUPLICATE_INVOICE", "AMOUNT_ABOVE_VENDOR_AVERAGE", "FIRST_PAYMENT_THIS_QUARTER"],
        shap_reasons=[
            ShapReason(feature="DUPLICATE_INVOICE", value=1, contribution=45),
            ShapReason(feature="AMOUNT_ABOVE_VENDOR_AVERAGE", value=2.3, contribution=20),
            ShapReason(feature="FIRST_PAYMENT_THIS_QUARTER", value=1, contribution=7),
        ],
    )
    s.risks[PR_188] = RiskScore(score=41, level=RiskLevel.MEDIUM, model_version="rules-0.1")
    s.risks[PR_189] = RiskScore(score=8, level=RiskLevel.LOW, model_version="rules-0.1")
    s.risks[PR_190] = RiskScore(score=12, level=RiskLevel.LOW, model_version="rules-0.1")
    attach_sample_files(s)
    # the sample company is on Business, so the demo never runs into the end of a trial
    period_end = datetime.now(UTC).replace(microsecond=0) + timedelta(days=30)
    for company, plan in ((SAHARA, "business"), (OTHER, "starter")):
        s.subscriptions[company] = Subscription(company_id=company, plan=plan, status="active",
                                                started_at=_at("2026-06-15T09:00:00"), current_period_end=period_end)
    return s


# The rest of the 130 demo invoices. Invoice and payment ids by set: base + the number in the manifest id,
# so INV-012 is invoice 512 (payment 212) and STRESS3-004 is invoice 704 (payment 404).
DEMO_ID_BASES = {"INV": (500, 200), "STRESS": (600, 300), "STRESS2": (650, 350), "STRESS3": (700, 400)}
DEMO_INVOICE_BASE, DEMO_PAYMENT_BASE = DEMO_ID_BASES["INV"]
DEMO_VENDOR_BASE, DEMO_ACCOUNT_BASE = 4, 5  # vendors 5-21 and their accounts 6-22
PAY_UNTIL = date(2026, 11, 7)  # invoices dated after this are still waiting for a payment request
EMAIL_SET = "clear_invoices_20"  # the newest set arrived through the e-mail intake (n8n workflow 1)


def _demo_ids(manifest_id: str) -> tuple[int, int]:
    """(invoice id, payment id) of a demo invoice."""
    prefix, number = manifest_id.rsplit("-", 1)
    invoice_base, payment_base = DEMO_ID_BASES[prefix]
    return invoice_base + int(number), payment_base + int(number)


def demo_store() -> Store:
    """seeded_store() plus the rest of the team's 130 synthetic invoices, for the demo database and local runs.

    Kept apart from seeded_store() so the tests' sample data stays small and stable. Every invoice has its PDF:
    paid history from July to early November (the dashboard's spend), the latest ones waiting for a payment
    request, the duplicates and bank-detail mismatches flagged, and the newest hard-to-read scans left for a person.
    """
    s = seeded_store()
    demo = demo_invoices()
    used = {manifest_id: inv_id for inv_id, manifest_id in DEMO_FILES.items()}
    vendor_of = {index: vid for vid, index in SAMPLE_VENDORS.items()}
    account_of = {SAFWA: ACC_SAFWA, NOUR: ACC_NOUR_OLD, NILE_SUPPLY: ACC_NILE_SUPPLY, PIONEERS: ACC_PIONEERS}
    created = _at("2026-06-15T09:00:00")
    other_indexes = sorted({r["vendor_index"] for r in demo.values()} - set(vendor_of))
    for n, index in enumerate(other_indexes, start=1):
        vid, aid = DEMO_VENDOR_BASE + n, DEMO_ACCOUNT_BASE + n
        row = _vendor_row(index)
        vendor_of[index], account_of[vid] = vid, aid
        s.vendors[vid] = Vendor(id=vid, company_id=SAHARA, name=vendor_display_name(row), tax_id=row["tax_id"],
                                created_at=created)
        s.bank_accounts[aid] = BankAccount(id=aid, company_id=SAHARA, vendor_id=vid, bank_name=row["vendor_bank"],
                                           iban=row["vendor_master_iban"], status=BankAccountStatus.VERIFIED,
                                           created_at=created)
        s.paid_counts[aid] = 0

    now = datetime.now(UTC).replace(microsecond=0)
    clerks = (ACCOUNTANT_1, ACCOUNTANT_2)
    for manifest_id, row in demo.items():
        if manifest_id in used:
            continue
        no = int(manifest_id.rsplit("-", 1)[1])
        (inv_id, payment_id), vid = _demo_ids(manifest_id), vendor_of[row["vendor_index"]]
        invoice_date = date.fromisoformat(row["invoice_date"])
        uploaded = datetime.combine(invoice_date + timedelta(days=1), datetime.min.time(), UTC).replace(hour=10)
        label = row["expected_label"]
        extra: dict = {"ocr_confidence": OCR_CONFIDENCE[row.get("quality_tier", "clean")]}
        if label == "duplicate":
            original = row["duplicate_of"]
            status = InvoiceStatus.FLAGGED
            extra["duplicate_of"] = used.get(original, _demo_ids(original)[0])
            extra["extraction_issues"] = ["POSSIBLE_DUPLICATE"]
        elif label == "bank_account_mismatch_review":
            status = InvoiceStatus.FLAGGED
            extra["extraction_issues"] = ["BANK_ACCOUNT_MISMATCH"]
        elif label == "low_quality_review":
            status = InvoiceStatus.NEEDS_REVIEW
            extra["extraction_issues"] = ["LOW_CONFIDENCE"]
        elif invoice_date > PAY_UNTIL:
            status = InvoiceStatus.VALIDATED
        else:
            status = InvoiceStatus.PAID_SIMULATED
        by_email = row.get("set") == EMAIL_SET
        s.invoices[inv_id] = Invoice(
            id=inv_id, company_id=SAHARA, vendor_id=vid, status=status,
            source=InvoiceSource.EMAIL if by_email else InvoiceSource.UPLOAD,
            file_key=f"invoices/sample/{inv_id:04d}.pdf", file_sha256=_sample_sha(inv_id),
            uploaded_by=None if by_email else clerks[no % 2], created_at=min(uploaded, now), fields=_fields(row),
            **extra,
        )
        if status is InvoiceStatus.PAID_SIMULATED:
            paid_at = min(uploaded + timedelta(days=5, hours=3), now - timedelta(days=1))
            account = account_of[vid]
            s.payment_requests[payment_id] = PaymentRecord(
                id=payment_id, company_id=SAHARA, vendor_id=vid, bank_account_id=account,
                invoice_id=inv_id, amount=Decimal(_amount(row)), currency="EGP",
                status=InvoiceStatus.PAID_SIMULATED, creator_id=clerks[no % 2],
                created_at=paid_at - timedelta(hours=20), paid_at=paid_at,
            )
            s.paid_counts[account] = s.paid_counts.get(account, 0) + 1
    attach_sample_files(s)
    return s


SAMPLE_ITEMS = {"Safwa Stationery": "Office supplies", "Al Nour Maintenance": "Maintenance service",
                "Nile Supply Co.": "Office supplies", "Pioneers Equipment": "Network equipment"}


def _demo_file(invoice_id: int) -> str | None:
    """The demo invoice (manifest id) a sample invoice is: DEMO_FILES, or the set's id base + n for the rest."""
    if invoice_id in DEMO_FILES:
        return DEMO_FILES[invoice_id]
    for prefix, (base, _) in sorted(DEMO_ID_BASES.items(), key=lambda kv: -kv[1][0]):
        if invoice_id > base:
            manifest_id = f"{prefix}-{invoice_id - base:03d}"
            return manifest_id if manifest_id in demo_invoices() and manifest_id not in DEMO_FILES.values() else None
    return None


def sample_invoice_file(s: Store, invoice: Invoice) -> bytes:
    """The invoice's PDF: the demo invoice it is, else one drawn from what the data knows about it."""
    manifest_id = _demo_file(invoice.id)
    if manifest_id and invoice.company_id == SAHARA and (path := DEMO_DIR / f"{manifest_id}.pdf").exists():
        return path.read_bytes()
    from .sample_invoice import render

    f = invoice.fields
    vendor = s.vendors[invoice.vendor_id].name if invoice.vendor_id in s.vendors else (f.vendor if f else "Vendor")
    amount = f.amount if f else next((p.amount for p in s.payment_requests.values() if p.invoice_id == invoice.id),
                                     Decimal("0"))
    english = vendor.split(" / ")[-1]
    return render(vendor=english, invoice_no=f.invoice_no if f else f"INV-{invoice.id:04d}",
                  invoice_date=f.date if f else invoice.created_at.date(), total=amount,
                  buyer=s.companies[invoice.company_id].name,
                  description=SAMPLE_ITEMS.get(english, "Goods and services"),
                  iban=f.iban if f else None, currency=f.currency if f else "EGP")


def attach_sample_files(s: Store) -> None:
    """Every sample invoice gets a real file: its hash becomes the file's sha256 and the bytes are stored."""
    for invoice in s.invoices.values():
        if (invoice.company_id, invoice.file_sha256) in s.files:
            continue
        pdf = sample_invoice_file(s, invoice)
        sha = hashlib.sha256(pdf).hexdigest()
        s.invoices[invoice.id] = invoice.model_copy(update={"file_sha256": sha,
                                                            "file_key": f"invoices/sample/{invoice.id:04d}.pdf"})
        s.files[(invoice.company_id, sha)] = ("application/pdf", pdf)
