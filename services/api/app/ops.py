"""Operations endpoints for n8n's automation workflows (n8n/README.md, contract 4).

    GET  /v1/ops/summary            counts for approval reminders, the bank-hold watch and the daily digest
    POST /v1/ops/retry-extraction   read again the invoices the reader missed (DOWN_ISSUES, ONE_RETRY_ISSUES)

Caller: n8n with X-Service-Token = N8N_OPS_TOKEN and X-Company-Id. The token is valid here only (not for uploads,
not for the gateway). The summary holds counts, ages and ids, never amounts, vendor names or bank details, so
it can go to Telegram as it is. Nothing here approves, pays or changes a bank account: the retry only runs the
same reading and checks as an upload, and a person still validates what it finds.
"""
import hmac
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from securefin_contracts import BankAccountStatus, InvoiceSource, InvoiceStatus

from . import invoices
from .deps import GatewayDep, StoreDep, get_store
from .store import DataStore

router = APIRouter(prefix="/v1/ops", include_in_schema=False)
log = logging.getLogger("api.ops")
# Reader or AI provider down: nothing was wrong with the file, so it is read again every run until it works.
DOWN_ISSUES = {"EXTRACTOR_UNAVAILABLE", "LLM_UNAVAILABLE"}
# The text was read but the AI gave no usable fields (bad JSON, time budget): read again once; failing twice is the
# file, not the moment, so REREAD_FAILED stops paying for the same failing call every 15 minutes.
ONE_RETRY_ISSUES = {"EXTRACTION_FAILED"}
REREAD_FAILED = "REREAD_FAILED"
# n8n waits 300 s for the answer (workflow 7). One file can take up to EXTRACTOR_TIMEOUT_S (180 s), so no new file is
# started after this many seconds; the rest wait for the next run instead of n8n timing out and calling again.
RETRY_BUDGET_S = 60
# OCR_FAILED is not here: the image itself is unreadable, the same file gives the same answer.


def _waiting_for_reread(invoice) -> bool:
    """Read again only what no person has touched: still NEEDS-REVIEW, no fields entered, file kept."""
    issues = set(invoice.extraction_issues)
    retryable = issues & DOWN_ISSUES or (issues & ONE_RETRY_ISSUES and REREAD_FAILED not in issues)
    return bool(retryable) and invoice.status == InvoiceStatus.NEEDS_REVIEW and invoice.fields is None         and bool(invoice.file_sha256)


def ops_company(
    store: Annotated[DataStore, Depends(get_store)],
    x_service_token: Annotated[str | None, Header()] = None,
    x_company_id: Annotated[int | None, Header()] = None,
) -> int:
    expected = os.environ.get("N8N_OPS_TOKEN", "")
    if len(expected) < 32 or not x_service_token or \
            not hmac.compare_digest(x_service_token.encode(), expected.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid ops token")
    if x_company_id is None or store.company(x_company_id) is None:
        raise HTTPException(422, "X-Company-Id must name an existing company")
    return x_company_id


CompanyDep = Annotated[int, Depends(ops_company)]


def _hours(since: datetime, now: datetime) -> float:
    return round((now - since).total_seconds() / 3600, 1)


@router.get("/summary")
def summary(company_id: CompanyDep, store: StoreDep,
            sla_hours: Annotated[float, Query(gt=0, le=720)] = 4) -> dict:
    now = datetime.now(UTC)
    invoices = store.company_invoices(company_id)
    requests = store.company_requests(company_id)
    waiting = sorted((r for r in requests if r.status == InvoiceStatus.PENDING_APPROVAL), key=lambda r: r.created_at)
    over = [r for r in waiting if _hours(r.created_at, now) >= sla_hours]
    held = [a for v in store.company_vendors(company_id) for a in store.vendor_accounts(v.id, company_id)
            if a.status == BankAccountStatus.ON_HOLD]
    week = now - timedelta(days=7)
    day = now - timedelta(days=1)

    def count(state: InvoiceStatus) -> int:
        return sum(i.status == state for i in invoices)

    return {
        "company_id": company_id,
        "generated_at": now.replace(microsecond=0).isoformat(),
        "approvals": {
            "waiting": len(waiting),
            "oldest_hours": _hours(waiting[0].created_at, now) if waiting else 0,
            "sla_hours": sla_hours,
            "over_sla": len(over),
            "over_sla_ids": [r.id for r in over][:10],
        },
        "invoices": {
            "needs_review": count(InvoiceStatus.NEEDS_REVIEW),
            "flagged": count(InvoiceStatus.FLAGGED),
            "ready_for_payment_request": count(InvoiceStatus.VALIDATED),
            "extractor_missed": sum(_waiting_for_reread(i) for i in invoices),
            "received_24h": sum(i.created_at >= day for i in invoices),
            "received_by_email_7d": sum(i.source == InvoiceSource.EMAIL and i.created_at >= week for i in invoices),
        },
        "bank_changes": {
            "on_hold": len(held),
            "ready_to_confirm": sum(a.hold_until is not None and a.hold_until <= now for a in held),
            "hold_ends_24h": sum(a.hold_until is not None and now < a.hold_until <= now + timedelta(hours=24)
                                 for a in held),
            "ready_vendor_ids": sorted({a.vendor_id for a in held if a.hold_until and a.hold_until <= now})[:10],
        },
        "payments": {
            "paid_7d": sum(r.status == InvoiceStatus.PAID_SIMULATED and r.paid_at is not None and r.paid_at >= week
                           for r in requests),
        },
    }


@router.post("/retry-extraction")
def retry_extraction(company_id: CompanyDep, store: StoreDep, gateway: GatewayDep,
                     limit: Annotated[int, Query(ge=1, le=25)] = 10) -> dict:
    """Read again up to `limit` invoices the reader missed, oldest first. Stops at the first answer that says the
    reader or the AI is still down: trying the rest now only waits on timeouts. Invoices a person already touched
    are left alone. A receipt keeps its reimbursement rules: paid to the employee, the shop is not a vendor."""
    missed = sorted((i for i in store.company_invoices(company_id) if _waiting_for_reread(i)),
                    key=lambda i: i.created_at)
    done: list[dict] = []
    still_down = False
    started = time.monotonic()
    for invoice in missed[:limit]:
        if time.monotonic() - started > float(os.environ.get("RETRY_BUDGET_S", RETRY_BUDGET_S)):
            break
        stored = store.invoice_file(company_id, invoice.file_sha256)
        if stored is None:
            continue
        content_type, body = stored
        suffix = os.path.splitext(invoice.file_key)[1].lower() or ".pdf"
        extracted = invoices._extract(body, suffix, content_type)
        if extracted is None or DOWN_ISSUES & set(extracted.issue_codes):
            still_down = True
            break
        claim = store.claim_for_invoice(company_id, invoice.id)
        a = invoices._assess(store, company_id, extracted, exclude_id=invoice.id, reimbursement=claim is not None,
                             payee_vendor_id=store.employee_vendor(company_id, claim.employee_id) if claim else None)
        if ONE_RETRY_ISSUES & set(a.issues):
            a.issues = [*a.issues, REREAD_FAILED]  # failed twice: a person enters it, no more automatic tries
        store.update_invoice(invoice.id, status=a.state, fields=a.fields.model_dump() if a.fields else None,
                             vendor_id=a.vendor_id, duplicate_of=a.duplicate_of, category=a.category,
                             extraction_issues=a.issues, ocr_confidence=a.confidence)
        try:
            gateway.record_event(company_id, None, "invoice_reread", a.state.value,
                                 {"invoice_id": invoice.id, "status": a.state.value, "issues": a.issues, "via": "n8n"})
        except Exception:  # noqa: BLE001 - same as an n8n upload: the invoice is updated, a missing entry is logged
            log.warning("invoice_reread not recorded in the audit log")
        done.append({"invoice_id": invoice.id, "status": a.state.value})
    return {"company_id": company_id, "waiting": len(missed), "reread": done, "extractor_down": still_down,
            "left": len(missed) - len(done)}
