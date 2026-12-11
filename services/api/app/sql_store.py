"""DataStore on PostgreSQL (SQLite in tests), through the tables in db.py.

Rows are turned into the same contract models the in-memory Store returns, so routes
cannot tell the two apart. Each method is one short transaction.

Reads for one company run as role securefin_app with app.company_id set (migration 0001), so PostgreSQL's
row-level security filters them as well as the WHERE clause. Lookups that come before the company is known
(the signed-in user, service-to-service reads by id) and the sample-data loader use the owner login.
"""
from contextlib import contextmanager
from datetime import UTC, datetime

from securefin_contracts import (
    ApprovalResult,
    ApprovalStatus,
    BankAccount,
    BankAccountStatus,
    Company,
    Invoice,
    InvoiceStatus,
    Language,
    RiskScore,
    Role,
    User,
    Vendor,
)
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .db import (
    ApprovalResponseRow,
    BankAccountRow,
    CompanyRow,
    EmployeePayeeRow,
    InvoiceFileRow,
    InvoiceLineItemRow,
    InvoiceRow,
    PaymentRequestRow,
    PaymentRiskRow,
    ReimbursementClaimRow,
    SubscriptionRow,
    UserRow,
    VendorRow,
)
from .models import ACCOUNT_FACTS, Claim, PaymentRecord, Subscription
from .store import ApprovalEntry, DuplicateRecord, PaymentStateConflict, Store, same_invoice_no


def _utc(value):
    # SQLite gives back naive datetimes; everything is stored in UTC.
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _cols(row, *, skip: tuple[str, ...] = ()) -> dict:
    return {c.key: _utc(getattr(row, c.key)) for c in row.__table__.columns if c.key not in skip}


def _user(row: UserRow | None) -> User | None:
    return User.model_validate(_cols(row, skip=("password_hash",))) if row else None


def _company(row: CompanyRow | None) -> Company | None:
    return Company.model_validate(_cols(row)) if row else None


def _vendor(row: VendorRow | None) -> Vendor | None:
    return Vendor.model_validate(_cols(row)) if row else None


def _account(row: BankAccountRow | None) -> BankAccount | None:
    return BankAccount.model_validate(_cols(row, skip=("requested_by", "times_paid"))) if row else None


def _invoice(row: InvoiceRow | None) -> Invoice | None:
    return Invoice.model_validate(_cols(row)) if row else None


def _payment(row: PaymentRequestRow | None) -> PaymentRecord | None:
    return PaymentRecord.model_validate(_cols(row)) if row else None


class SqlStore:
    def __init__(self, engine: Engine):
        self._session = sessionmaker(engine, expire_on_commit=False)

    def _one(self, stmt):
        with self._session() as s:
            return s.scalars(stmt).first()

    @contextmanager
    def _tenant(self, company_id: int):
        """A transaction (reads and writes) that PostgreSQL limits to one company: role securefin_app and
        app.company_id, so row-level security filters every statement. No-op on SQLite."""
        with self._session() as s, s.begin():
            if s.get_bind().dialect.name == "postgresql":
                s.execute(text("SET LOCAL ROLE securefin_app"))
                s.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)})
            yield s

    def _tenant_one(self, company_id: int, stmt):
        with self._tenant(company_id) as s:
            return s.scalars(stmt).first()

    def _scoped(self, model, item_id: int, company_id: int):
        return self._tenant_one(company_id, select(model).where(model.id == item_id, model.company_id == company_id))

    # -- reads -----------------------------------------------------------------

    def user(self, user_id: int) -> User | None:
        return _user(self._one(select(UserRow).where(UserRow.id == user_id)))

    def vendor(self, vendor_id: int, company_id: int) -> Vendor | None:
        return _vendor(self._scoped(VendorRow, vendor_id, company_id))

    def invoice(self, invoice_id: int, company_id: int) -> Invoice | None:
        return _invoice(self._scoped(InvoiceRow, invoice_id, company_id))

    def invoice_by_id(self, invoice_id: int) -> Invoice | None:
        return _invoice(self._one(select(InvoiceRow).where(InvoiceRow.id == invoice_id)))

    def payment_request(self, request_id: int, company_id: int) -> PaymentRecord | None:
        return _payment(self._scoped(PaymentRequestRow, request_id, company_id))

    def payment_request_by_id(self, request_id: int) -> PaymentRecord | None:
        return _payment(self._one(select(PaymentRequestRow).where(PaymentRequestRow.id == request_id)))

    def bank_account(self, account_id: int, company_id: int) -> BankAccount | None:
        return _account(self._scoped(BankAccountRow, account_id, company_id))

    def vendor_accounts(self, vendor_id: int, company_id: int) -> list[BankAccount]:
        with self._tenant(company_id) as s:
            rows = s.scalars(select(BankAccountRow).where(
                BankAccountRow.vendor_id == vendor_id, BankAccountRow.company_id == company_id,
            ).order_by(BankAccountRow.id))
            return [_account(r) for r in rows]

    def times_paid(self, account_id: int) -> int:
        return self._one(select(BankAccountRow.times_paid).where(BankAccountRow.id == account_id)) or 0

    def bank_change_requester(self, vendor_id: int) -> User | None:
        user_id = self._one(select(BankAccountRow.requested_by).where(
            BankAccountRow.vendor_id == vendor_id, BankAccountRow.status == BankAccountStatus.ON_HOLD.value,
            BankAccountRow.requested_by.is_not(None)))
        return self.user(user_id) if user_id is not None else None

    def pending_requests(self, company_id: int) -> list[PaymentRecord]:
        with self._tenant(company_id) as s:
            rows = s.scalars(select(PaymentRequestRow).where(
                PaymentRequestRow.company_id == company_id,
                PaymentRequestRow.status == InvoiceStatus.PENDING_APPROVAL.value,
            ).order_by(PaymentRequestRow.created_at))
            return [_payment(r) for r in rows]

    def flagged_invoice_count(self, company_id: int) -> int:
        return self._tenant_one(company_id, select(func.count()).select_from(InvoiceRow).where(
            InvoiceRow.company_id == company_id, InvoiceRow.status == InvoiceStatus.FLAGGED.value))

    def on_hold_account_count(self, company_id: int) -> int:
        return self._tenant_one(company_id, select(func.count()).select_from(BankAccountRow).where(
            BankAccountRow.company_id == company_id, BankAccountRow.status == BankAccountStatus.ON_HOLD.value))

    def risk(self, request_id: int) -> RiskScore | None:
        row = self._one(select(PaymentRiskRow).where(PaymentRiskRow.payment_request_id == request_id))
        return RiskScore.model_validate(_cols(row, skip=("payment_request_id",))) if row else None

    def approvals(self, request_id: int) -> list[ApprovalEntry]:
        with self._session() as s:
            rows = s.scalars(select(ApprovalResponseRow).where(
                ApprovalResponseRow.payment_request_id == request_id,
                ApprovalResponseRow.status != ApprovalStatus.EXPIRED.value,
            ).order_by(ApprovalResponseRow.id))
            return [ApprovalEntry(approver_id=r.approver_id, approve=r.approve, at=_utc(r.at)) for r in rows]

    def approval_result(self, request_id: int) -> ApprovalResult | None:
        row = self._one(select(ApprovalResponseRow).where(ApprovalResponseRow.payment_request_id == request_id)
                        .order_by(ApprovalResponseRow.id.desc()))
        if row is None:
            return None
        return ApprovalResult(payment_request_id=request_id, status=row.status, reasons=row.reasons,
                              approvals_received=row.approvals_received, approvals_required=row.approvals_required)

    def risks_for(self, request_ids: list[int]) -> dict[int, RiskScore]:
        if not request_ids:
            return {}
        with self._session() as s:
            rows = s.scalars(select(PaymentRiskRow).where(PaymentRiskRow.payment_request_id.in_(request_ids)))
            return {r.payment_request_id: RiskScore.model_validate(_cols(r, skip=("payment_request_id",)))
                    for r in rows}

    def approval_results_for(self, request_ids: list[int]) -> dict[int, ApprovalResult]:
        """The newest response per request, like approval_result()."""
        if not request_ids:
            return {}
        with self._session() as s:
            rows = s.scalars(select(ApprovalResponseRow)
                             .where(ApprovalResponseRow.payment_request_id.in_(request_ids))
                             .order_by(ApprovalResponseRow.id))  # ascending: the newest overwrites
            return {r.payment_request_id: ApprovalResult(
                        payment_request_id=r.payment_request_id, status=r.status, reasons=r.reasons,
                        approvals_received=r.approvals_received, approvals_required=r.approvals_required)
                    for r in rows}

    # -- writes ----------------------------------------------------------------

    def set_request_status(self, request_id: int, status: InvoiceStatus) -> None:
        with self._session.begin() as s:
            s.execute(update(PaymentRequestRow).where(PaymentRequestRow.id == request_id).values(status=status.value))

    def record_approval(self, approver_id: int, approve: bool, result: ApprovalResult) -> None:
        with self._session.begin() as s:
            company_id = s.scalar(select(PaymentRequestRow.company_id)
                                  .where(PaymentRequestRow.id == result.payment_request_id))
            s.add(ApprovalResponseRow(
                company_id=company_id, payment_request_id=result.payment_request_id, approver_id=approver_id,
                approve=approve, status=result.status.value, approvals_received=result.approvals_received,
                approvals_required=result.approvals_required, reasons=result.reasons, at=datetime.now(UTC),
            ))

    def mark_paid(self, request_id: int) -> PaymentRecord:
        """PAID_SIMULATED and one more payment to that account, in one transaction."""
        with self._session.begin() as s:
            row = s.get(PaymentRequestRow, request_id, with_for_update=True)
            # Re-checked under the row lock: a second, concurrent execute waits here and then finds it paid.
            if row is None or row.status != InvoiceStatus.PENDING_APPROVAL.value:
                raise PaymentStateConflict(request_id)
            row.status = InvoiceStatus.PAID_SIMULATED.value
            row.paid_at = datetime.now(UTC)
            s.execute(update(BankAccountRow).where(BankAccountRow.id == row.bank_account_id)
                      .values(times_paid=BankAccountRow.times_paid + 1))
            return _payment(row)

    def company_invoices(self, company_id: int) -> list[Invoice]:
        with self._tenant(company_id) as s:
            rows = s.scalars(select(InvoiceRow).where(InvoiceRow.company_id == company_id).order_by(InvoiceRow.id))
            return [_invoice(r) for r in rows]

    def company_requests(self, company_id: int) -> list[PaymentRecord]:
        with self._tenant(company_id) as s:
            rows = s.scalars(select(PaymentRequestRow).where(PaymentRequestRow.company_id == company_id)
                             .order_by(PaymentRequestRow.id))
            return [_payment(r) for r in rows]

    def set_account_status(self, account_id: int, status: BankAccountStatus) -> None:
        with self._session.begin() as s:
            s.execute(update(BankAccountRow).where(BankAccountRow.id == account_id).values(status=status.value))

    # -- sign-in, companies and users -------------------------------------------

    def company(self, company_id: int) -> Company | None:
        return _company(self._one(select(CompanyRow).where(CompanyRow.id == company_id)))

    def user_by_email(self, email: str) -> User | None:
        return _user(self._one(select(UserRow).where(func.lower(UserRow.email) == email.strip().lower())))

    def password_hash(self, user_id: int) -> str | None:
        return self._one(select(UserRow.password_hash).where(UserRow.id == user_id))

    def set_password(self, user_id: int, password_hash: str) -> None:
        with self._session.begin() as s:
            s.execute(update(UserRow).where(UserRow.id == user_id).values(password_hash=password_hash))

    def add_company(self, name: str, tax_id: str | None = None, default_language: Language = Language.AR) -> Company:
        with self._session.begin() as s:
            row = CompanyRow(name=name, tax_id=tax_id, default_language=default_language.value,
                             created_at=datetime.now(UTC))
            s.add(row)
            s.flush()
            return _company(row)

    def add_user(self, company_id: int, email: str, full_name: str, role: Role, language: Language,
                 password_hash: str | None) -> User:
        if self.user_by_email(email) is not None:
            raise DuplicateRecord("email")
        try:
            with self._session.begin() as s:
                row = UserRow(company_id=company_id, email=email.strip().lower(), full_name=full_name, role=role.value,
                              language=language.value, is_active=True, created_at=datetime.now(UTC),
                              password_hash=password_hash)
                s.add(row)
                s.flush()
                return _user(row)
        except IntegrityError:
            raise DuplicateRecord("email") from None

    def update_user(self, user_id: int, **changes) -> User:
        values = {k: (v.value if hasattr(v, "value") else v) for k, v in changes.items()}
        with self._session.begin() as s:
            s.execute(update(UserRow).where(UserRow.id == user_id).values(**values))
        return self.user(user_id)

    def company_users(self, company_id: int) -> list[User]:
        with self._tenant(company_id) as s:
            rows = s.scalars(select(UserRow).where(UserRow.company_id == company_id).order_by(UserRow.id))
            return [_user(r) for r in rows]

    # -- vendors and bank accounts ----------------------------------------------

    def company_vendors(self, company_id: int) -> list[Vendor]:
        with self._tenant(company_id) as s:
            rows = s.scalars(select(VendorRow).where(VendorRow.company_id == company_id)
                             .order_by(func.lower(VendorRow.name)))
            return [_vendor(r) for r in rows]

    def subscription(self, company_id: int) -> Subscription | None:
        row = self._tenant_one(company_id, select(SubscriptionRow).where(SubscriptionRow.company_id == company_id))
        if row is None:
            return None
        return Subscription(company_id=row.company_id, plan=row.plan, status=row.status,
                            started_at=_utc(row.started_at), current_period_end=_utc(row.current_period_end),
                            updated_by=row.updated_by)

    def set_subscription(self, sub: Subscription) -> None:
        with self._tenant(sub.company_id) as s:
            row = s.get(SubscriptionRow, sub.company_id)
            if row is None:
                s.add(SubscriptionRow(**sub.model_dump()))
            else:
                for k, v in sub.model_dump().items():
                    setattr(row, k, v)

    def employee_vendor(self, company_id: int, user_id: int) -> int | None:
        row = self._tenant_one(company_id, select(EmployeePayeeRow).where(
            EmployeePayeeRow.company_id == company_id, EmployeePayeeRow.user_id == user_id))
        return row.vendor_id if row else None

    def link_employee_vendor(self, company_id: int, user_id: int, vendor_id: int) -> None:
        with self._tenant(company_id) as s:
            s.add(EmployeePayeeRow(company_id=company_id, user_id=user_id, vendor_id=vendor_id))

    def employee_of_vendor(self, company_id: int, vendor_id: int) -> int | None:
        row = self._tenant_one(company_id, select(EmployeePayeeRow).where(
            EmployeePayeeRow.company_id == company_id, EmployeePayeeRow.vendor_id == vendor_id))
        return row.user_id if row else None

    def add_claim(self, company_id: int, invoice_id: int, employee_id: int, note: str) -> Claim:
        try:
            with self._tenant(company_id) as s:
                row = ReimbursementClaimRow(company_id=company_id, invoice_id=invoice_id, employee_id=employee_id,
                                            note=note, created_at=datetime.now(UTC).replace(microsecond=0))
                s.add(row)
                s.flush()
                return _claim(row)
        except IntegrityError:
            raise DuplicateRecord("invoice_id") from None

    def company_claims(self, company_id: int) -> list[Claim]:
        with self._tenant(company_id) as s:
            rows = s.scalars(select(ReimbursementClaimRow).where(ReimbursementClaimRow.company_id == company_id)
                             .order_by(ReimbursementClaimRow.id.desc()))
            return [_claim(r) for r in rows]

    def claim_for_invoice(self, company_id: int, invoice_id: int) -> Claim | None:
        row = self._tenant_one(company_id, select(ReimbursementClaimRow).where(
            ReimbursementClaimRow.company_id == company_id, ReimbursementClaimRow.invoice_id == invoice_id))
        return _claim(row) if row else None

    def add_vendor(self, company_id: int, name: str, tax_id: str | None = None) -> Vendor:
        with self._session.begin() as s:
            row = VendorRow(company_id=company_id, name=name, tax_id=tax_id, created_at=datetime.now(UTC))
            s.add(row)
            s.flush()
            return _vendor(row)

    def add_bank_account(self, company_id: int, vendor_id: int, bank_name: str, iban: str, requested_by: int,
                         hold_until: datetime) -> BankAccount:
        try:
            with self._session.begin() as s:
                row = BankAccountRow(company_id=company_id, vendor_id=vendor_id, bank_name=bank_name, iban=iban,
                                     status=BankAccountStatus.ON_HOLD.value, hold_until=hold_until,
                                     requested_by=requested_by, times_paid=0, created_at=datetime.now(UTC))
                s.add(row)
                s.flush()
                return _account(row)
        except IntegrityError:  # uq_bank_accounts_one_on_hold_per_vendor: a change is already waiting
            raise DuplicateRecord("on_hold account") from None

    def verify_account(self, account_id: int, verified_by: int) -> None:
        with self._session.begin() as s:
            s.execute(update(BankAccountRow).where(BankAccountRow.id == account_id)
                      .values(status=BankAccountStatus.VERIFIED.value, verified_by=verified_by))

    # -- invoices and payment requests ------------------------------------------

    def invoice_by_sha(self, company_id: int, file_sha256: str) -> Invoice | None:
        return _invoice(self._tenant_one(company_id, select(InvoiceRow).where(
            InvoiceRow.company_id == company_id, InvoiceRow.file_sha256 == file_sha256)))

    def invoice_by_number(self, company_id: int, vendor_id: int, invoice_no: str,
                          exclude_id: int | None = None) -> Invoice | None:
        # invoice_no lives inside the JSON fields; a company has few enough invoices per vendor to compare here
        with self._tenant(company_id) as s:
            rows = s.scalars(select(InvoiceRow).where(InvoiceRow.company_id == company_id,
                                                      InvoiceRow.vendor_id == vendor_id).order_by(InvoiceRow.id))
            for row in rows:
                inv = _invoice(row)
                if inv.id != exclude_id and inv.fields is not None and same_invoice_no(inv.fields.invoice_no,
                                                                                       invoice_no):
                    return inv
        return None

    def save_invoice_file(self, company_id: int, file_sha256: str, content_type: str, content: bytes) -> None:
        with self._tenant(company_id) as s:
            if s.get(InvoiceFileRow, (company_id, file_sha256)) is None:
                s.add(InvoiceFileRow(company_id=company_id, file_sha256=file_sha256, content_type=content_type,
                                     content=content, created_at=datetime.now(UTC).replace(microsecond=0)))

    def has_invoice_file(self, company_id: int, file_sha256: str) -> bool:
        with self._tenant(company_id) as s:
            return s.scalar(select(InvoiceFileRow.file_sha256).where(
                InvoiceFileRow.company_id == company_id, InvoiceFileRow.file_sha256 == file_sha256)) is not None

    def invoice_file(self, company_id: int, file_sha256: str) -> tuple[str, bytes] | None:
        row = self._tenant_one(company_id, select(InvoiceFileRow).where(
            InvoiceFileRow.company_id == company_id, InvoiceFileRow.file_sha256 == file_sha256))
        return (row.content_type, row.content) if row else None

    def add_invoice(self, **fields) -> Invoice:
        draft = Invoice(id=0, **fields)  # validates every field before anything is written
        data = draft.model_dump(mode="json", exclude={"id"})
        data["created_at"] = draft.created_at
        try:
            with self._session.begin() as s:
                row = InvoiceRow(**data)
                s.add(row)
                s.flush()
                invoice = draft.model_copy(update={"id": row.id})
                s.add_all(_line_items(invoice))
                return _invoice(row)
        except IntegrityError:
            raise DuplicateRecord("file_sha256") from None

    def update_invoice(self, invoice_id: int, **changes) -> Invoice:
        current = self.invoice_by_id(invoice_id)
        updated = Invoice.model_validate({**current.model_dump(), **changes})
        data = updated.model_dump(mode="json", exclude={"id", "created_at", "company_id"})
        with self._session.begin() as s:
            s.execute(update(InvoiceRow).where(InvoiceRow.id == invoice_id).values(**data))
        return self.invoice_by_id(invoice_id)

    def add_payment_request(self, **fields) -> PaymentRecord:
        draft = PaymentRecord(id=0, **fields)
        try:
            with self._session.begin() as s:
                row = PaymentRequestRow(**{**draft.model_dump(mode="python", exclude={"id"} | ACCOUNT_FACTS),
                                           "status": draft.status.value})
                s.add(row)
                s.flush()
                return _payment(row)
        except IntegrityError:  # uq_payment_requests_one_active_per_invoice: another request won the race
            raise DuplicateRecord("active payment request") from None

    def set_risk(self, request_id: int, risk: RiskScore) -> None:
        with self._session.begin() as s:
            s.merge(PaymentRiskRow(payment_request_id=request_id, **risk.model_dump(mode="json")))

    # -- loading ---------------------------------------------------------------

    def is_empty(self) -> bool:
        return not self._one(select(func.count()).select_from(CompanyRow))

    def load(self, data: Store) -> None:
        """Insert everything in an in-memory Store, e.g. the sample data, in one transaction."""
        with self._session.begin() as s:
            _insert_all(s, data)
            if s.get_bind().dialect.name == "postgresql":
                # rows came with their own ids: move each id sequence past them so new rows do not collide
                for table in ("companies", "users", "vendors", "bank_accounts", "invoices", "invoice_line_items",
                              "payment_requests"):
                    # table names from the fixed tuple above, never from input
                    s.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "  # nosec B608
                                   f"(SELECT coalesce(max(id), 0) + 1 FROM {table}), false)"))


def _claim(row: ReimbursementClaimRow) -> Claim:
    return Claim(id=row.id, company_id=row.company_id, invoice_id=row.invoice_id, employee_id=row.employee_id,
                 note=row.note, created_at=_utc(row.created_at))


def _line_items(inv: Invoice) -> list[InvoiceLineItemRow]:
    """The extractor's line items as NUMERIC rows, numbered from 1 in document order."""
    items = inv.fields.line_items if inv.fields else []
    return [InvoiceLineItemRow(company_id=inv.company_id, invoice_id=inv.id, position=n, description=item.description,
                               quantity=item.quantity, unit_price=item.unit_price)
            for n, item in enumerate(items, start=1)]


def _insert_all(s: Session, data: Store) -> None:
    def dumped(model, **extra) -> dict:
        return {**model.model_dump(mode="python"), **extra}

    s.add_all(CompanyRow(**dumped(c, default_language=c.default_language.value)) for c in data.companies.values())
    s.add_all(UserRow(**dumped(u, role=u.role.value, language=u.language.value), password_hash=data.passwords.get(u.id))
              for u in data.users.values())
    s.add_all(VendorRow(**dumped(v)) for v in data.vendors.values())
    s.flush()
    requested_by = {vendor_id: user_id for vendor_id, user_id in data.bank_change_requested_by.items()}
    s.add_all(BankAccountRow(
        **dumped(a, status=a.status.value), times_paid=data.times_paid(a.id),
        requested_by=requested_by.get(a.vendor_id) if a.status == BankAccountStatus.ON_HOLD else None,
    ) for a in data.bank_accounts.values())
    for inv in sorted(data.invoices.values(), key=lambda i: i.id):  # an invoice can point to an earlier one
        s.add(InvoiceRow(**{**inv.model_dump(mode="json"), "created_at": inv.created_at}))
        s.flush()
        s.add_all(_line_items(inv))
    s.add_all(PaymentRequestRow(**{**p.model_dump(mode="python", exclude=ACCOUNT_FACTS), "status": p.status.value})
              for p in data.payment_requests.values())
    s.flush()
    s.add_all(PaymentRiskRow(payment_request_id=rid, **r.model_dump(mode="json"))
              for rid, r in data.risks.items())
    s.flush()
    created = datetime.now(UTC).replace(microsecond=0)
    _insert_per_company(s, [SubscriptionRow(**sub.model_dump()) for sub in data.subscriptions.values()] + [
        InvoiceFileRow(company_id=company_id, file_sha256=sha, content_type=content_type, content=content,
                       created_at=created)
        for (company_id, sha), (content_type, content) in data.files.items()])


def _insert_per_company(s: Session, rows: list) -> None:
    """Rows of tables with FORCE row-level security (migrations 0003-0005): even the table owner must name the
    company, so on PostgreSQL each company's rows go in with app.company_id set to it."""
    if s.get_bind().dialect.name != "postgresql":
        s.add_all(rows)
        return
    by_company: dict[int, list] = {}
    for row in rows:
        by_company.setdefault(row.company_id, []).append(row)
    for company_id, group in by_company.items():
        s.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)})
        s.add_all(group)
        s.flush()
    s.execute(text("SELECT set_config('app.company_id', '', true)"))
