"""Invoice intake (PDF item 1) and the invoice review screen.

    POST /v1/invoices/upload       multipart: file (+ source, sender, sha256 from n8n)
        - a signed-in Accountant or Admin (Bearer / dev login), or
        - n8n with X-Service-Token = N8N_INTAKE_TOKEN and X-Company-Id (accepted on this endpoint only)
    GET  /invoices/{id}/view       invoice + vendor + the invoice it duplicates + its payment request
    GET  /invoices/{id}/file       the stored file (kept in the database: table invoice_files)
    POST /invoices/{id}/review     {action: validate | not_duplicate | reject, fields?, vendor_id?}

The file goes to the quarantined extractor (EXTRACTOR_URL/v1/extract); its status, fields, issue codes, OCR confidence
and category are stored. Hidden instructions (SUSPICIOUS_INSTRUCTIONS) keep the invoice in NEEDS-REVIEW whatever
else the extractor said. The same file twice in one company is refused (409), by sha256 of the bytes.
"""
import hashlib
import hmac
import logging
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from securefin_contracts import (
    BankAccountStatus,
    ExtractResponse,
    Invoice,
    InvoiceData,
    InvoiceSource,
    InvoiceStatus,
    Role,
    User,
)

from .deps import FinanceDep, GatewayDep, StoreDep, UserDep, current_user, get_store
from .routes import record_event
from .schemas import InvoiceView
from .store import DataStore, DuplicateRecord

router = APIRouter()
log = logging.getLogger("api.invoices")

ALLOWED = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}
MAX_BYTES = 10 * 1024 * 1024
SUSPICIOUS = "SUSPICIOUS_INSTRUCTIONS"
UPLOADER_ROLES = {Role.ADMIN, Role.ACCOUNTANT}


class Uploader(BaseModel):
    company_id: int
    user: User | None  # None = n8n (e-mail intake)
    source: InvoiceSource


def upload_caller(
    request: Request,
    store: Annotated[DataStore, Depends(get_store)],
    x_service_token: Annotated[str | None, Header()] = None,
    x_company_id: Annotated[int | None, Header()] = None,
) -> Uploader:
    """n8n's token is accepted here and nowhere else; everyone else needs a signed-in Accountant or Admin."""
    if x_service_token is not None:
        expected = os.environ.get("N8N_INTAKE_TOKEN", "")
        # same rule as the ops and agent tokens: this one uploads into any company, so a weak value keeps it closed
        if len(expected) < 32 or expected.startswith("change-me") or \
                not hmac.compare_digest(x_service_token.encode(), expected.encode()):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid intake token")
        if x_company_id is None or store.company(x_company_id) is None:
            raise HTTPException(422, "X-Company-Id must name an existing company")
        return Uploader(company_id=x_company_id, user=None, source=InvoiceSource.EMAIL)
    user = current_user(store, request.headers.get("authorization"),
                        int(request.headers["x-user-id"]) if request.headers.get("x-user-id", "").isdigit() else None)
    if user.role not in UPLOADER_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["your role cannot upload invoices"])
    return Uploader(company_id=user.company_id, user=user, source=InvoiceSource.UPLOAD)


def _extract(body: bytes, suffix: str, content_type: str | None) -> ExtractResponse | None:
    """The extractor's answer, or None when it is down or answers something unusable (the invoice is then kept for
    a person to read: NEEDS-REVIEW)."""
    url = os.environ.get("EXTRACTOR_URL", "http://extractor:8000").rstrip("/") + "/v1/extract"
    try:
        resp = httpx.post(url, files={"file": (f"upload{suffix}", body, content_type or "application/octet-stream")},
                          timeout=float(os.environ.get("EXTRACTOR_TIMEOUT_S", "180")))
    except httpx.HTTPError as e:
        log.warning("extractor unavailable: %s", type(e).__name__)
        return None
    if resp.status_code != 200:
        log.warning("extractor answered HTTP %s", resp.status_code)
        return None
    try:
        return ExtractResponse.model_validate_json(resp.content)
    except ValidationError:
        log.warning("extractor answer does not fit ExtractResponse")
        return None


def _norm(name: str) -> str:
    return " ".join(name.lower().replace("co.", "").replace("ltd", "").split())


def _match_vendor(store: DataStore, company_id: int, name: str | None) -> int | None:
    if not name:
        return None
    wanted = _norm(name)
    if not wanted:
        return None
    vendors = store.company_vendors(company_id)
    exact = [v.id for v in vendors if _norm(v.name) == wanted]
    if exact:
        return exact[0]
    partial = [v.id for v in vendors
               if (len(have := _norm(v.name)) >= 4 and have in wanted) or (len(wanted) >= 4 and wanted in have)]
    # "Nile" fits both "Nile Trading" and "Nile Supplies": guessing could pay the wrong vendor, so a person picks
    return partial[0] if len(partial) == 1 else None


_CONTENT_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                  ".webp": "image/webp", ".tif": "image/tiff", ".tiff": "image/tiff"}


def _content_type(file_key: str) -> str:
    return _CONTENT_TYPES.get(Path(file_key).suffix.lower(), "application/octet-stream")


@router.post("/v1/invoices/upload", status_code=status.HTTP_201_CREATED)
def upload_invoice(
    caller: Annotated[Uploader, Depends(upload_caller)],
    store: StoreDep,
    gateway: GatewayDep,
    file: Annotated[UploadFile, File()],
    sha256: Annotated[str | None, Form()] = None,
) -> InvoiceView:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"allowed types: {sorted(ALLOWED)}")
    body = file.file.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise HTTPException(413, "file larger than 10 MB")
    if not body:
        raise HTTPException(422, "the file is empty")
    if sha256 and sha256.lower() != hashlib.sha256(body).hexdigest():
        raise HTTPException(422, "sha256 does not match the file")
    invoice = ingest(store, gateway, caller, body, suffix, file.content_type)
    return _view(store, invoice)


class Assessment(BaseModel):
    state: InvoiceStatus
    fields: InvoiceData | None
    confidence: float | None
    category: str | None
    issues: list[str]
    vendor_id: int | None
    duplicate_of: int | None


def _assess(store: DataStore, company_id: int, extracted: ExtractResponse | None, *, reimbursement: bool = False,
            payee_vendor_id: int | None = None, exclude_id: int | None = None) -> Assessment:
    """The extractor's answer checked against the company's data: vendor, duplicate, bank account, review gate.
    The same rules for a new upload and for an invoice read again (ops.retry_extraction, exclude_id = itself)."""
    issues: list[str] = []
    fields: InvoiceData | None = None
    if extracted is None:
        state, issues = InvoiceStatus.NEEDS_REVIEW, ["EXTRACTOR_UNAVAILABLE"]
        confidence, category = None, None
    else:
        state, fields, confidence, category = extracted.status, extracted.data, extracted.ocr_confidence, \
            extracted.category
        issues = list(extracted.issue_codes)

    vendor_id = payee_vendor_id if reimbursement else _match_vendor(store, company_id,
                                                                     fields.vendor if fields else None)
    duplicate_of = None
    if reimbursement and vendor_id is None:
        issues.append("NO_REIMBURSEMENT_ACCOUNT")
    elif reimbursement:
        pass  # the shop on the receipt is not a vendor of the company: nothing to match or compare
    elif fields is not None and vendor_id is not None:
        earlier = store.invoice_by_number(company_id, vendor_id, fields.invoice_no, exclude_id=exclude_id)
        if earlier is not None:
            duplicate_of = earlier.id
            issues.append("POSSIBLE_DUPLICATE")
        if fields.iban:
            verified = {a.iban for a in store.vendor_accounts(vendor_id, company_id)
                        if a.status == BankAccountStatus.VERIFIED}
            if verified and fields.iban.replace(" ", "").upper() not in verified:
                issues.append("BANK_ACCOUNT_MISMATCH")
    if fields is not None and vendor_id is None and not reimbursement:
        issues.append("UNKNOWN_VENDOR")

    issues = list(dict.fromkeys(issues))[:20]
    if SUSPICIOUS in issues or state == InvoiceStatus.NEEDS_REVIEW:
        state = InvoiceStatus.NEEDS_REVIEW  # hidden instructions: a person reads it first, whatever else was found
    elif duplicate_of is not None or "BANK_ACCOUNT_MISMATCH" in issues:
        state = InvoiceStatus.FLAGGED
    elif state not in (InvoiceStatus.VALIDATED, InvoiceStatus.FLAGGED):
        state = InvoiceStatus.NEEDS_REVIEW

    return Assessment(state=state, fields=fields, confidence=confidence, category=category, issues=issues,
                      vendor_id=vendor_id, duplicate_of=duplicate_of)


def ingest(store: DataStore, gateway, caller: Uploader, body: bytes, suffix: str, content_type: str | None, *,
           payee_vendor_id: int | None = None, reimbursement: bool = False) -> Invoice:
    """Read one file and store it as an invoice: the same reader and checks for an upload, n8n's e-mail and an
    employee's receipt. A receipt (reimbursement=True) is paid to the employee's payee (payee_vendor_id), so the shop
    printed on it is not matched against the vendor registry."""
    sha = hashlib.sha256(body).hexdigest()
    if (existing := store.invoice_by_sha(caller.company_id, sha)) is not None:
        # the same bytes again: still refused, but an invoice saved before files were kept gets its file back
        store.save_invoice_file(caller.company_id, sha, _content_type(f"invoice{suffix}"), body)
        raise HTTPException(status.HTTP_409_CONFLICT,
                            {"message": "this file was already uploaded", "invoice_id": existing.id})

    from .billing import require_room

    require_room(store, caller.company_id, "invoices")  # 402 when the plan's monthly invoices are used up
    a = _assess(store, caller.company_id, _extract(body, suffix, content_type), reimbursement=reimbursement,
                payee_vendor_id=payee_vendor_id)
    state, fields, confidence, category = a.state, a.fields, a.confidence, a.category
    issues, vendor_id, duplicate_of = a.issues, a.vendor_id, a.duplicate_of

    try:
        invoice = store.add_invoice(
            company_id=caller.company_id, vendor_id=vendor_id, source=caller.source, status=state, fields=fields,
            file_key=f"invoices/{caller.company_id}/{sha[:2]}/{sha}{suffix}", file_sha256=sha,
            duplicate_of=duplicate_of, category=category, uploaded_by=caller.user.id if caller.user else None,
            created_at=datetime.now(UTC).replace(microsecond=0), extraction_issues=issues, ocr_confidence=confidence)
    except DuplicateRecord:
        raise HTTPException(status.HTTP_409_CONFLICT, {"message": "this file was already uploaded"}) from None
    store.save_invoice_file(caller.company_id, sha, _content_type(f"invoice{suffix}"), body)
    if caller.user is not None:
        record_event(gateway, caller.user, "invoice_upload", state.value,
                     {"invoice_id": invoice.id, "status": state.value, "issues": issues,
                      **({"via": "reimbursement"} if reimbursement else {})})
    else:
        try:
            gateway.record_event(caller.company_id, None, "invoice_upload", state.value,
                                 {"invoice_id": invoice.id, "status": state.value, "issues": issues, "via": "n8n"})
        except Exception:  # noqa: BLE001 - the invoice is stored; a missing log entry is reported, not fatal
            log.warning("invoice_upload not recorded in the audit log")
    return invoice


def _view(store: DataStore, invoice: Invoice) -> InvoiceView:
    requests = [p for p in store.company_requests(invoice.company_id) if p.invoice_id == invoice.id]
    return InvoiceView(
        invoice=invoice,
        vendor=store.vendor(invoice.vendor_id, invoice.company_id) if invoice.vendor_id else None,
        duplicate_of_invoice=store.invoice(invoice.duplicate_of, invoice.company_id) if invoice.duplicate_of else None,
        payment_request_id=max((p.id for p in requests), default=None),
        has_file=bool(invoice.file_sha256) and store.has_invoice_file(invoice.company_id, invoice.file_sha256),
    )


@router.get("/invoices/{invoice_id}/view")
def invoice_view(invoice_id: int, user: UserDep, store: StoreDep) -> InvoiceView:
    invoice = store.invoice(invoice_id, user.company_id)
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "invoice not found")
    return _view(store, invoice)


@router.get("/invoices/{invoice_id}/file")
def invoice_file(invoice_id: int, user: UserDep, store: StoreDep) -> Response:
    invoice = store.invoice(invoice_id, user.company_id)
    stored = store.invoice_file(user.company_id, invoice.file_sha256) if invoice and invoice.file_sha256 else None
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "file not stored")
    content_type, content = stored
    return Response(content, media_type=content_type,
                    headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff",
                             "Cache-Control": "private, max-age=3600"})


class FieldCorrections(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    vendor: str | None = Field(default=None, max_length=200)
    invoice_no: str | None = Field(default=None, max_length=64)
    date: str | None = None
    amount: Decimal | None = Field(default=None, gt=0)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["validate", "not_duplicate", "reject"]
    vendor_id: int | None = Field(default=None, gt=0)
    fields: FieldCorrections | None = None
    comment: str = Field(default="", max_length=500)


@router.post("/invoices/{invoice_id}/review")
def review_invoice(invoice_id: int, body: ReviewIn, user: FinanceDep, store: StoreDep,
                   gateway: GatewayDep) -> InvoiceView:
    """A person's decision on an invoice the checks stopped. A corrected IBAN is never accepted here: payments go
    only to the vendor's verified account."""
    invoice = store.invoice(invoice_id, user.company_id)
    if invoice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "invoice not found")
    claim = store.claim_for_invoice(user.company_id, invoice.id)
    if claim is not None and claim.employee_id == user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, ["you cannot review your own expense claim"])
    if invoice.status in (InvoiceStatus.PENDING_APPROVAL, InvoiceStatus.PAID_SIMULATED):
        raise HTTPException(status.HTTP_409_CONFLICT, [f"invoice is {invoice.status.value}: it cannot be changed"])
    changes: dict = {}
    if body.vendor_id is not None:
        if store.vendor(body.vendor_id, user.company_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "vendor not found")
        changes["vendor_id"] = body.vendor_id
    if body.fields is not None:
        corrections = body.fields.model_dump(exclude_none=True)
        if corrections:
            base = invoice.fields.model_dump() if invoice.fields else {}
            merged = {**base, **corrections}
            confidence = dict(merged.get("field_confidence") or {})
            for key in corrections:
                confidence[key] = 1.0  # checked by a person
            merged["field_confidence"] = confidence
            try:
                changes["fields"] = InvoiceData.model_validate(merged)
            except ValidationError as e:
                raise HTTPException(422,
                                    [f"invalid fields: {e.error_count()} error(s)"]) from None

    if body.action == "reject":
        changes["status"] = InvoiceStatus.REJECTED
    else:
        target_fields = changes.get("fields", invoice.fields)
        target_vendor = changes.get("vendor_id", invoice.vendor_id)
        if target_fields is None or target_vendor is None:
            raise HTTPException(422,
                                ["vendor, invoice number, date and amount are needed before validating"])
        if body.action == "not_duplicate":
            changes["duplicate_of"] = None
        else:
            # the vendor or the invoice number may have been set or corrected here: check for a duplicate again
            earlier = store.invoice_by_number(user.company_id, target_vendor, target_fields.invoice_no,
                                              exclude_id=invoice.id)
            duplicate_of = invoice.duplicate_of or (earlier.id if earlier else None)
            if duplicate_of:
                if not invoice.duplicate_of:
                    store.update_invoice(invoice.id, duplicate_of=duplicate_of, status=InvoiceStatus.FLAGGED,
                                         extraction_issues=list(dict.fromkeys(
                                             [*invoice.extraction_issues, "POSSIBLE_DUPLICATE"])))
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    [f"this invoice looks like a duplicate of invoice {duplicate_of}: "
                                     "confirm it is not, or reject it"])
        changes["status"] = InvoiceStatus.VALIDATED
        # read and confirmed by a person: the "could not be read" notes no longer apply
        cleared = {"UNKNOWN_VENDOR", "LLM_UNAVAILABLE", "EXTRACTOR_UNAVAILABLE", "OCR_FAILED",
                   "EXTRACTION_FAILED", "REREAD_FAILED"} |({"POSSIBLE_DUPLICATE"} if body.action == "not_duplicate" else set())
        changes["extraction_issues"] = [c for c in invoice.extraction_issues if c not in cleared]
    # recorded before the change, and required: no review without its audit entry (fail closed)
    record_event(gateway, user, "invoice_review", body.action,
                 {"invoice_id": invoice.id, "action": body.action, "from": invoice.status.value,
                  "to": changes["status"].value, **_review_diff(invoice, changes)}, required=True)
    updated = store.update_invoice(invoice.id, **{k: (v.model_dump() if isinstance(v, BaseModel) else v)
                                                  for k, v in changes.items()})
    return _view(store, updated)


_AUDITED_FIELDS = ("vendor", "invoice_no", "date", "amount", "currency")


def _review_diff(invoice: Invoice, changes: dict) -> dict:
    """Old and new value of every field a person changed (never the IBAN, which review cannot change anyway)."""
    diff: dict = {}
    if "vendor_id" in changes and changes["vendor_id"] != invoice.vendor_id:
        diff["vendor_id"] = {"old": invoice.vendor_id, "new": changes["vendor_id"]}
    new = changes.get("fields")
    if new is not None:
        old = invoice.fields
        for name in _AUDITED_FIELDS:
            before = getattr(old, name, None) if old else None
            after = getattr(new, name, None)
            if before != after:
                diff[name] = {"old": None if before is None else str(before),
                              "new": None if after is None else str(after)}
    return {"changed": diff} if diff else {}
