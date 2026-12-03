"""Import Egyptian e-invoices (ETA, Egyptian Tax Authority e-invoicing system, document format v1.0).

    POST /v1/invoices/import-eta    an ETA document (JSON), a list of them, or {"documents": [...]} (max 50)

An ETA document is structured and signed by the issuer, so there is no OCR and no LLM: the fields are read as they
are, then checked by code like any other invoice:

- the document is an invoice ("I"), and when the portal status is present it must be "Valid";
- it is addressed to this company (receiver.id = the company's tax id, when the company has one);
- the lines add up: sum(invoiceLines.total) - extraDiscountAmount = totalAmount (0.05 tolerance);
- the issuer is a known vendor (by tax id, else by name), and the same vendor + internalID is not already stored.

Each stored invoice gets a PDF drawn from the document (the review page shows it); the same document imported twice
is refused like the same file uploaded twice. Only an Accountant or Admin imports.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from securefin_contracts import InvoiceData, InvoiceSource, InvoiceStatus, LineItem

from .billing import require_room
from .deps import FinanceDep, GatewayDep, StoreDep
from .invoices import _match_vendor, _view
from .routes import record_event
from .sample_invoice import render
from .schemas import InvoiceView
from .store import DataStore, DuplicateRecord

log = logging.getLogger(__name__)
router = APIRouter(tags=["invoices"])
MAX_DOCUMENTS = 50
TOLERANCE = Decimal("0.05")


class _Party(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: str | None = None
    id: str | None = Field(default=None, max_length=30)
    name: str = Field(min_length=1, max_length=200)


class _Value(BaseModel):
    model_config = ConfigDict(extra="ignore")
    currencySold: str = "EGP"
    amountEGP: Decimal = Decimal(0)
    amountSold: Decimal | None = None


class _Line(BaseModel):
    model_config = ConfigDict(extra="ignore")
    description: str = Field(min_length=1, max_length=300)
    quantity: Decimal = Field(gt=0)
    unitValue: _Value
    total: Decimal = Field(ge=0)


class _Tax(BaseModel):
    model_config = ConfigDict(extra="ignore")
    taxType: str
    amount: Decimal = Decimal(0)


class EtaDocument(BaseModel):
    """The fields of an ETA document SecureFin reads; everything else in it (signatures, codes) is kept out."""
    model_config = ConfigDict(extra="ignore")
    issuer: _Party
    receiver: _Party
    documentType: str = "I"
    dateTimeIssued: datetime
    internalID: str = Field(min_length=1, max_length=64)
    invoiceLines: list[_Line] = Field(min_length=1, max_length=500)
    taxTotals: list[_Tax] = Field(default_factory=list)
    extraDiscountAmount: Decimal = Decimal(0)
    totalAmount: Decimal = Field(gt=0)
    uuid: str | None = Field(default=None, max_length=80)
    status: str | None = None


class ImportResult(BaseModel):
    index: int
    ok: bool
    invoice: InvoiceView | None = None
    errors: list[str] = Field(default_factory=list)


def _documents(body: Any) -> list[Any]:
    if isinstance(body, dict) and "documents" in body:
        body = body["documents"]
    docs = body if isinstance(body, list) else [body]
    if not docs or len(docs) > MAX_DOCUMENTS:
        raise HTTPException(422, [f"send 1 to {MAX_DOCUMENTS} ETA documents"])
    return docs


def _checks(doc: EtaDocument, company_tax_id: str | None) -> list[str]:
    codes = []
    if doc.documentType.upper() != "I":
        codes.append("ETA_NOT_AN_INVOICE")
    if doc.status and doc.status.strip().lower() != "valid":
        codes.append("ETA_NOT_VALID")
    if company_tax_id and doc.receiver.id and doc.receiver.id.strip() != company_tax_id.strip():
        codes.append("ETA_NOT_ADDRESSED_TO_COMPANY")
    lines = sum((line.total for line in doc.invoiceLines), Decimal(0))
    if abs(lines - doc.extraDiscountAmount - doc.totalAmount) > TOLERANCE:
        codes.append("TOTAL_MISMATCH")
    return codes


def _vendor_id(store: DataStore, company_id: int, issuer: _Party) -> int | None:
    if issuer.id:
        for vendor in store.company_vendors(company_id):
            if vendor.tax_id and vendor.tax_id.strip() == issuer.id.strip():
                return vendor.id
    return _match_vendor(store, company_id, issuer.name)


def _pdf(doc: EtaDocument, buyer: str, currency: str) -> bytes:
    tax = sum((t.amount for t in doc.taxTotals), Decimal(0))
    items = [(line.description, line.quantity, line.unitValue.amountSold or line.unitValue.amountEGP)
             for line in doc.invoiceLines]
    notes = [f"Issuer tax id: {doc.issuer.id or '-'}    Receiver tax id: {doc.receiver.id or '-'}"]
    if doc.uuid:
        notes.append(f"ETA UUID: {doc.uuid}")
    return render(vendor=doc.issuer.name, invoice_no=doc.internalID, invoice_date=doc.dateTimeIssued.date(),
                  total=doc.totalAmount, tax=tax, buyer=buyer, items=items, currency=currency,
                  title="E-INVOICE (ETA)", notes=notes,
                  footer="Drawn by SecureFin from the ETA e-invoice document; the signed JSON is the original.")


@router.post("/v1/invoices/import-eta")
def import_eta(body: Annotated[Any, Body()], user: FinanceDep, store: StoreDep, gateway: GatewayDep) -> list[ImportResult]:
    """Import ETA e-invoice documents. Each one is reported on its own: a bad document does not stop the others."""
    company = store.company(user.company_id)
    results: list[ImportResult] = []
    for index, raw in enumerate(_documents(body)):
        try:
            doc = EtaDocument.model_validate(raw)
        except ValidationError as e:
            results.append(ImportResult(index=index, ok=False, errors=[
                f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()[:5]]))
            continue
        currency = (doc.invoiceLines[0].unitValue.currencySold or "EGP").upper()[:3]
        try:
            fields = InvoiceData(
                vendor=doc.issuer.name, invoice_no=doc.internalID, date=doc.dateTimeIssued.date(),
                amount=doc.totalAmount, currency=currency if len(currency) == 3 else "EGP",
                line_items=[LineItem(description=line.description[:300], quantity=line.quantity,
                                     unit_price=line.unitValue.amountSold or line.unitValue.amountEGP)
                            for line in doc.invoiceLines],
                field_confidence={k: 1.0 for k in ("vendor", "invoice_no", "date", "amount")})
        except (ValidationError, InvalidOperation) as e:
            results.append(ImportResult(index=index, ok=False, errors=[f"fields: {e}"[:300]]))
            continue

        issues = _checks(doc, company.tax_id if company else None)
        vendor_id = _vendor_id(store, user.company_id, doc.issuer)
        duplicate_of = None
        if vendor_id is None:
            issues.append("UNKNOWN_VENDOR")
        elif (earlier := store.invoice_by_number(user.company_id, vendor_id, doc.internalID)) is not None:
            duplicate_of = earlier.id
            issues.append("POSSIBLE_DUPLICATE")
        blocking = {"ETA_NOT_AN_INVOICE", "ETA_NOT_VALID", "ETA_NOT_ADDRESSED_TO_COMPANY", "TOTAL_MISMATCH",
                    "POSSIBLE_DUPLICATE"}
        state = InvoiceStatus.FLAGGED if blocking & set(issues) else InvoiceStatus.VALIDATED

        try:
            require_room(store, user.company_id, "invoices")
        except HTTPException as limit:
            results.append(ImportResult(index=index, ok=False, errors=list(limit.detail)))
            continue
        pdf = _pdf(doc, company.name if company else "", fields.currency)
        sha = hashlib.sha256(pdf).hexdigest()
        if (existing := store.invoice_by_sha(user.company_id, sha)) is not None:
            results.append(ImportResult(index=index, ok=False,
                                        errors=[f"already imported as invoice {existing.id}"]))
            continue
        key = f"eta/{doc.uuid}.pdf" if doc.uuid else f"eta/{sha[:2]}/{sha}.pdf"
        try:
            invoice = store.add_invoice(
                company_id=user.company_id, vendor_id=vendor_id, source=InvoiceSource.ETA, status=state,
                fields=fields, file_key=key, file_sha256=sha, duplicate_of=duplicate_of, category=None,
                uploaded_by=user.id, created_at=datetime.now(UTC).replace(microsecond=0),
                extraction_issues=issues, ocr_confidence=1.0)
        except DuplicateRecord:
            results.append(ImportResult(index=index, ok=False, errors=["already imported"]))
            continue
        store.save_invoice_file(user.company_id, sha, "application/pdf", pdf)
        record_event(gateway, user, "invoice_upload", state.value,
                     {"invoice_id": invoice.id, "status": state.value, "issues": issues, "via": "eta",
                      "eta_uuid": doc.uuid, "document_sha256": hashlib.sha256(
                          json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()})
        results.append(ImportResult(index=index, ok=True, invoice=_view(store, invoice)))
    if not any(r.ok for r in results) and results and all(r.errors for r in results):
        log.info("ETA import: nothing imported (%s documents)", len(results))
    return results
