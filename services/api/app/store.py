"""The data store the routes use, and an in-memory implementation with sample data.

DataStore is the interface; Store keeps everything in memory (local runs without a
database, and fast tests) and SqlStore in sql_store.py keeps it in PostgreSQL.
Every company-facing lookup takes the caller's company_id: a record from another
company is "not found", never "forbidden", so its existence does not leak.
"""

import hashlib
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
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
DELTA, OTHER = 1, 2
KARIM, MONA, SARA, OMAR, VIEWER, OUTSIDER = 1, 2, 3, 4, 5, 6
NILE, EGPACK, CAIRONET, AMAL = 1, 2, 3, 4
ACC_NILE, ACC_EGPACK_OLD, ACC_EGPACK_NEW, ACC_CAIRONET, ACC_AMAL = 1, 2, 3, 4, 5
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


def seeded_store() -> Store:
    s = Store()
    created = _at("2026-10-01T09:00:00")

    for cid, name in [(DELTA, "Delta Trading Co."), (OTHER, "Other Test Co.")]:
        s.companies[cid] = Company(id=cid, name=name, created_at=created)

    for uid, company, key, name, role in [
        (KARIM, DELTA, "karim", "Karim Ashraf", Role.ADMIN),
        (MONA, DELTA, "mona", "Mona", Role.APPROVER),
        (SARA, DELTA, "sara", "Sara", Role.ACCOUNTANT),
        (OMAR, DELTA, "omar", "Omar", Role.ACCOUNTANT),
        (VIEWER, DELTA, "viewer", "Viewer", Role.VIEWER),
        (OUTSIDER, OTHER, "outsider", "Outside User", Role.ADMIN),
    ]:
        s.users[uid] = User(id=uid, company_id=company, email=f"{key}@example.com",
                            full_name=name, role=role, created_at=created)
        s.passwords[uid] = demo_password_hash()  # passwords.DEMO_PASSWORD, sample users only

    for vid, name in [(NILE, "Nile Paper"), (EGPACK, "Egyptian Packaging"),
                      (CAIRONET, "Cairo Net"), (AMAL, "Al Amal Transport")]:
        s.vendors[vid] = Vendor(id=vid, company_id=DELTA, name=name, created_at=created)

    # Fake IBANs with valid check digits.
    def add_account(aid: int, vendor: int, bank: str, iban: str, status: BankAccountStatus,
                    paid: int, hold_until: datetime | None = None) -> None:
        s.bank_accounts[aid] = BankAccount(id=aid, company_id=DELTA, vendor_id=vendor, bank_name=bank,
                                           iban=iban, status=status, hold_until=hold_until, created_at=created)
        s.paid_counts[aid] = paid

    add_account(ACC_NILE, NILE, "NBE", "EG380019000500000000263180002", BankAccountStatus.VERIFIED, 9)
    add_account(ACC_EGPACK_OLD, EGPACK, "NBE", "EG430019000500000000263180009", BankAccountStatus.VERIFIED, 14)
    add_account(ACC_EGPACK_NEW, EGPACK, "BM", "EG670037012400000000017907115", BankAccountStatus.ON_HOLD, 0,
                hold_until=_at("2026-11-04T19:15:00"))
    add_account(ACC_CAIRONET, CAIRONET, "CIB", "EG030010000000000100012345678", BankAccountStatus.VERIFIED, 22)
    add_account(ACC_AMAL, AMAL, "NBE", "EG450019000500000000099112233", BankAccountStatus.VERIFIED, 5)
    s.bank_change_requested_by[EGPACK] = OMAR

    # Every invoice a sample record points to exists, so the same data loads into PostgreSQL
    # with its foreign keys: 371 is the earlier, paid invoice that 412 duplicates.
    s.invoices[INV_0371] = Invoice(
        id=INV_0371, company_id=DELTA, vendor_id=NILE, source=InvoiceSource.UPLOAD,
        status=InvoiceStatus.PAID_SIMULATED, file_key="invoices/sample/0371.pdf", file_sha256=_sample_sha("0371"), category="materials",
        uploaded_by=SARA, created_at=_at("2026-10-12T09:00:00"),
    )
    for inv_id, vendor in [(415, EGPACK), (416, CAIRONET), (417, AMAL)]:
        s.invoices[inv_id] = Invoice(
            id=inv_id, company_id=DELTA, vendor_id=vendor, source=InvoiceSource.UPLOAD,
            status=InvoiceStatus.VALIDATED, file_key=f"invoices/sample/0{inv_id}.pdf", file_sha256=_sample_sha(inv_id),
            uploaded_by=SARA, created_at=_at("2026-11-02T09:00:00"),
        )
    s.invoices[INV_0412] = Invoice(
        id=INV_0412, company_id=DELTA, vendor_id=NILE, source=InvoiceSource.UPLOAD, status=InvoiceStatus.FLAGGED,
        file_key="invoices/sample/0412.pdf", file_sha256=_sample_sha("0412"), duplicate_of=INV_0371,
        category="materials",
        uploaded_by=SARA, created_at=_at("2026-11-02T09:10:00"),
        fields=InvoiceData(
            vendor="Nile Paper", invoice_no="INV-2026-0412", date="2026-10-28", amount=Decimal("15400.00"),
            iban="EG380019000500000000263180002",
            field_confidence={"vendor": 0.98, "invoice_no": 0.97, "date": 0.95, "amount": 0.93, "iban": 0.72},
        ),
    )

    # Dated relative to start-up: the gateway voids approvals on a request older than its expiry
    # window (72 h by default), so fixed dates would make every sample request expired.
    now = datetime.now(UTC).replace(microsecond=0)

    def add_request(rid: int, vendor: int, account: int, invoice: int, amount: str, by: int, hours_ago: int) -> None:
        s.payment_requests[rid] = PaymentRecord(
            id=rid, company_id=DELTA, vendor_id=vendor, bank_account_id=account, invoice_id=invoice,
            amount=Decimal(amount), currency="EGP", status=InvoiceStatus.PENDING_APPROVAL,
            creator_id=by, created_at=now - timedelta(hours=hours_ago),
        )

    add_request(PR_187, NILE, ACC_NILE, INV_0412, "15400.00", SARA, hours_ago=6)
    add_request(PR_188, EGPACK, ACC_EGPACK_OLD, 415, "8750.00", SARA, hours_ago=5)
    add_request(PR_189, CAIRONET, ACC_CAIRONET, 416, "2300.00", OMAR, hours_ago=3)
    add_request(PR_190, AMAL, ACC_AMAL, 417, "12000.00", KARIM, hours_ago=2)

    # Paid sample payments, so the dashboard and the bank file have real rows: invoice 371 (October, the one 412
    # duplicates) and two paid this month (dated inside the current month, whatever day the api starts).
    month_start = now.replace(day=1, hour=0, minute=0, second=0)
    for rid, inv_id, vendor, account, amount, paid_at in [
        (PR_180, INV_0371, NILE, ACC_NILE, "15400.00", _at("2026-10-12T11:00:00")),
        (PR_181, INV_0381, CAIRONET, ACC_CAIRONET, "2300.00", max(now - timedelta(hours=30), month_start)),
        (PR_182, INV_0382, AMAL, ACC_AMAL, "6500.00", max(now - timedelta(hours=8), month_start)),
    ]:
        if inv_id not in s.invoices:
            s.invoices[inv_id] = Invoice(
                id=inv_id, company_id=DELTA, vendor_id=vendor, source=InvoiceSource.UPLOAD,
                status=InvoiceStatus.PAID_SIMULATED, file_key=f"invoices/sample/0{inv_id}.pdf",
                file_sha256=_sample_sha(inv_id), uploaded_by=SARA, created_at=paid_at - timedelta(days=2),
                fields=InvoiceData(vendor=s.vendors[vendor].name, invoice_no=f"INV-2026-0{inv_id}",
                                   date=(paid_at - timedelta(days=2)).date(), amount=Decimal(amount)),
            )
        s.payment_requests[rid] = PaymentRecord(
            id=rid, company_id=DELTA, vendor_id=vendor, bank_account_id=account, invoice_id=inv_id,
            amount=Decimal(amount), currency="EGP", status=InvoiceStatus.PAID_SIMULATED, creator_id=SARA,
            created_at=paid_at - timedelta(hours=20), paid_at=paid_at,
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
    for company, plan in ((DELTA, "business"), (OTHER, "starter")):
        s.subscriptions[company] = Subscription(company_id=company, plan=plan, status="active",
                                                started_at=_at("2026-10-01T09:00:00"), current_period_end=period_end)
    return s


SAMPLE_ITEMS = {"Nile Paper": "Printing paper and stationery", "Egyptian Packaging": "Packaging materials",
                "Cairo Net": "Internet and network services", "Al Amal Transport": "Transport services"}


def sample_invoice_file(s: Store, invoice: Invoice) -> bytes:
    """A PDF for a sample invoice, from what the data knows about it (fields, else its payment request)."""
    from .sample_invoice import render

    f = invoice.fields
    vendor = s.vendors[invoice.vendor_id].name if invoice.vendor_id in s.vendors else (f.vendor if f else "Vendor")
    amount = f.amount if f else next((p.amount for p in s.payment_requests.values() if p.invoice_id == invoice.id),
                                     Decimal("0"))
    return render(vendor=vendor, invoice_no=f.invoice_no if f else f"INV-{invoice.id:04d}",
                  invoice_date=f.date if f else invoice.created_at.date(), total=amount,
                  buyer=s.companies[invoice.company_id].name, description=SAMPLE_ITEMS.get(vendor, "Goods and services"),
                  iban=f.iban if f else None, currency=f.currency if f else "EGP")


def attach_sample_files(s: Store) -> None:
    """Every sample invoice gets a real file: its hash becomes the file's sha256 and the bytes are stored."""
    for invoice in s.invoices.values():
        pdf = sample_invoice_file(s, invoice)
        sha = hashlib.sha256(pdf).hexdigest()
        s.invoices[invoice.id] = invoice.model_copy(update={"file_sha256": sha,
                                                            "file_key": f"invoices/sample/{invoice.id:04d}.pdf"})
        s.files[(invoice.company_id, sha)] = ("application/pdf", pdf)
