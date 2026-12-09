"""Invoice pipeline (prompt chaining):
OCR -> LLM 1 (raw text -> fields) -> GATE 1 (checks) -> LLM 2 (category) -> GATE 2 (duplicate) -> result.
Saving to the database is the API's job; this returns a clear result object."""
import json
import logging
import os
import re
import time
from pathlib import Path

from ai_core.injection import CODE as INJECTION_CODE
from ai_core.injection import find_instructions
from ai_core.llm import Budget, BudgetExceeded, StructuredOutputError, get_llm
from ai_core.privacy import find_ibans, find_tax_ids, mask_sensitive
from ai_core.prompts import load_prompt, untrusted

from .ocr import extract_text_and_confidence
from .schemas import CATEGORIES, CategoryResult, ExtractionResult, InvoiceFields

log = logging.getLogger(__name__)

_SEEN: dict[str, str] = {}  # in-memory duplicate memory for local tests; the risk service replaces it


def _iban_ok(iban: str) -> bool:
    s = iban.replace(" ", "").upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", s):
        return False
    return int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 == 1


# Stable issue codes (stored with the invoice and used by the risk service) and their readable messages.
ISSUE_MESSAGES = {
    "NON_POSITIVE_TOTAL": "total is not positive",
    "TOTAL_MISMATCH": "subtotal + tax does not equal total",
    "LINE_ITEMS_MISMATCH": "line items do not add up to subtotal",
    "DUE_BEFORE_INVOICE": "due date is before invoice date",
    "IBAN_CHECKSUM_INVALID": "IBAN checksum is invalid",
    "LOW_CATEGORY_CONFIDENCE": "low-confidence category",
    "CATEGORIZATION_FAILED": "categorization failed",
    "POSSIBLE_DUPLICATE": "possible duplicate",
    INJECTION_CODE: "the document contains instructions aimed at the AI or the approval process",
}


def check_field_codes(f: InvoiceFields) -> list[str]:
    """GATE 1: business sanity checks on the extracted fields, as stable codes."""
    codes = []
    tol = max(1.0, abs(f.total_amount) * 0.005)
    if f.total_amount <= 0:
        codes.append("NON_POSITIVE_TOTAL")
    if f.subtotal is not None and f.tax_amount is not None and abs(f.subtotal + f.tax_amount - f.total_amount) > tol:
        codes.append("TOTAL_MISMATCH")
    items = [i.total for i in f.line_items if i.total is not None]
    if items and f.subtotal is not None and abs(sum(items) - f.subtotal) > tol:
        codes.append("LINE_ITEMS_MISMATCH")
    if f.invoice_date and f.due_date and f.due_date < f.invoice_date:
        codes.append("DUE_BEFORE_INVOICE")
    if f.iban and not _iban_ok(f.iban):
        codes.append("IBAN_CHECKSUM_INVALID")
    return codes


def check_fields(f: InvoiceFields) -> list[str]:
    """GATE 1 as readable messages (same text as before)."""
    return [ISSUE_MESSAGES[c] for c in check_field_codes(f)]


def _dup_key(f: InvoiceFields) -> str:
    vendor = re.sub(r"\W+", "", f.vendor_name.lower())
    return f"{vendor}|{f.invoice_number.lower()}|{f.total_amount:.2f}"


def process_invoice(path, *, invoice_id: str | None = None, llm_extract=None, llm_categorize=None,
                    seen: dict | None = None) -> ExtractionResult:
    seen = _SEEN if seen is None else seen
    budget = Budget(max_tokens=int(os.getenv("INVOICE_MAX_TOKENS", "12000")),
                    max_seconds=float(os.getenv("INVOICE_MAX_SECONDS", "90")))
    started = time.perf_counter()  # the whole invoice, OCR included (reported as `seconds`)

    def result(status, **kw):
        return ExtractionResult(status=status, usage={"tokens": budget.tokens},
                                seconds=round(time.perf_counter() - started, 2), **kw)

    # 1) OCR: plain code
    try:
        text, ocr_confidence = extract_text_and_confidence(path)
    except Exception as e:
        log.warning("OCR failed: %s", e)
        return result("FAILED", issues=[f"OCR failed: {e}"], issue_codes=["OCR_FAILED"])
    if len(text.strip()) < 20:
        return result("FAILED", issues=["OCR returned almost no text"], issue_codes=["OCR_FAILED"], ocr_chars=len(text))
    # The LLM time budget counts from here: a slow first OCR (model load or download) must not eat the LLM's time.
    budget.started = time.perf_counter()

    # IBAN and tax id are read by code and masked out of the text: they never reach the LLM provider.
    ibans, tax_ids = find_ibans(text), find_tax_ids(text)
    # Instructions hidden in the document are found by code, before and whatever the LLM reads (ai_core/injection).
    injected = find_instructions(text)

    # 2) LLM 1: the ONLY step that sees the (masked) OCR text. No tools; JSON only.
    system = load_prompt("extractor", json_schema=json.dumps(InvoiceFields.model_json_schema(), ensure_ascii=False))
    try:
        llm_extract = llm_extract or get_llm("extractor")
        fields = llm_extract.structured([{"role": "system", "content": system},
                                         {"role": "user", "content": untrusted(mask_sensitive(text))}],
                                        InvoiceFields, budget=budget)
    except (StructuredOutputError, BudgetExceeded) as e:
        log.warning("extraction failed after OCR (%s chars): %s", len(text), e)
        codes = ["EXTRACTION_FAILED"] + ([INJECTION_CODE] if injected else [])
        return result("FAILED", issues=[f"extraction failed: {e}"] + [ISSUE_MESSAGES[c] for c in codes if c in ISSUE_MESSAGES],
                      issue_codes=codes, ocr_chars=len(text))
    except Exception as e:  # noqa: BLE001 - no key, every provider out of quota, provider down: a person reads it
        log.warning("LLM unavailable for extraction: %s: %s", type(e).__name__, e)
        codes = ["LLM_UNAVAILABLE"] + ([INJECTION_CODE] if injected else [])
        return result("FAILED", issues=[f"LLM unavailable: {type(e).__name__}"]
                      + [ISSUE_MESSAGES[c] for c in codes if c in ISSUE_MESSAGES],
                      issue_codes=codes, ocr_chars=len(text), ocr_confidence=ocr_confidence)

    fields = fields.model_copy(update={"iban": ibans[0] if ibans else None,
                                       "tax_id": tax_ids[0] if tax_ids else None})

    # 3) GATE 1: checks in code
    codes = check_field_codes(fields)
    if injected:
        codes.append(INJECTION_CODE)
    issues = [ISSUE_MESSAGES[c] for c in codes]

    # 4) LLM 2: sees only the validated fields, never the raw text
    summary = {"vendor_name": fields.vendor_name, "total_amount": fields.total_amount, "currency": fields.currency,
               "items": [i.description for i in fields.line_items][:20]}
    system = load_prompt("categorize", categories=", ".join(CATEGORIES),
                         json_schema=json.dumps(CategoryResult.model_json_schema(), ensure_ascii=False))
    try:
        llm_categorize = llm_categorize or get_llm("categorizer")
        category = llm_categorize.structured([{"role": "system", "content": system},
                                              {"role": "user", "content": untrusted(json.dumps(summary, ensure_ascii=False))}],
                                             CategoryResult, budget=budget)
        if category.confidence < 0.5:
            codes.append("LOW_CATEGORY_CONFIDENCE")
            issues.append(ISSUE_MESSAGES["LOW_CATEGORY_CONFIDENCE"])
    except Exception as e:  # noqa: BLE001 - the category is optional: never lose the extracted fields over it
        category = None
        codes.append("CATEGORIZATION_FAILED")
        issues.append(f"{ISSUE_MESSAGES['CATEGORIZATION_FAILED']}: {e}")

    # 5) GATE 2: duplicate check
    key = _dup_key(fields)
    dup = seen.get(key)
    if dup:
        codes.append("POSSIBLE_DUPLICATE")
        issues.append(f"{ISSUE_MESSAGES['POSSIBLE_DUPLICATE']} of {dup}")
    else:
        seen[key] = invoice_id or Path(path).name

    return result("FLAGGED" if issues else "READY", fields=fields, category=category, issues=issues,
                  issue_codes=codes, ocr_confidence=ocr_confidence, duplicate_of=dup, ocr_chars=len(text))