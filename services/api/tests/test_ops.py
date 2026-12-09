"""n8n's operations endpoints (app/ops.py): counts for reminders and the digest, and the extraction retry."""
import json

import pytest
from app.store import ACCOUNTANT_1, NILE_SUPPLY, OTHER, PR_187, SAHARA
from securefin_contracts import ExtractResponse
from tests.test_api import as_user, client, gateway, store  # noqa: F401 (fixtures)
from tests.test_mvp import extracted, extractor, upload  # noqa: F401 (fixtures)

TOKEN = "t" * 40


@pytest.fixture(autouse=True)
def ops_token(monkeypatch):
    monkeypatch.setenv("N8N_OPS_TOKEN", TOKEN)


def ops(company=SAHARA, token=TOKEN):
    return {"X-Service-Token": token, "X-Company-Id": str(company)}


def test_token_and_company_are_required(client, monkeypatch):  # noqa: F811
    assert client.get("/v1/ops/summary").status_code == 401
    assert client.get("/v1/ops/summary", headers=ops(token="t" * 39)).status_code == 401
    assert client.get("/v1/ops/summary", headers=ops(company=999)).status_code == 422
    assert client.get("/v1/ops/summary", headers=as_user(ACCOUNTANT_1)).status_code == 401  # a session is not enough
    monkeypatch.setenv("N8N_OPS_TOKEN", "short")  # a weak token switches the endpoints off
    assert client.get("/v1/ops/summary", headers=ops(token="short")).status_code == 401


def test_summary_counts_without_amounts_names_or_ibans(client, store):  # noqa: F811
    r = client.get("/v1/ops/summary?sla_hours=4", headers=ops())
    assert r.status_code == 200, r.text
    body = r.json()
    approvals = body["approvals"]
    assert approvals["waiting"] == 4 and approvals["oldest_hours"] >= 5.9  # the four sample requests, 2-6 h old
    assert approvals["over_sla"] == 2 and set(approvals["over_sla_ids"]) == {PR_187, PR_187 + 1}  # 6 h and 5 h
    assert body["invoices"]["flagged"] == 1 and body["bank_changes"]["on_hold"] == 1
    assert body["bank_changes"]["ready_to_confirm"] + body["bank_changes"]["hold_ends_24h"] <= 1
    text = json.dumps(body)
    for leak in ("EG", "Safwa", "7047", "Nile", "@example.com"):
        assert leak not in text
    other = client.get("/v1/ops/summary", headers=ops(company=OTHER)).json()
    assert other["approvals"]["waiting"] == 0  # one company per call: no other tenant's counts


def test_retry_reads_again_only_what_the_extractor_missed(client, extractor, gateway):  # noqa: F811
    extractor.answer = None  # down during the upload
    missed = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
    assert missed["status"] == "NEEDS-REVIEW" and missed["extraction_issues"] == ["EXTRACTOR_UNAVAILABLE"]
    assert client.get("/v1/ops/summary", headers=ops()).json()["invoices"]["extractor_missed"] == 1

    r = client.post("/v1/ops/retry-extraction", headers=ops())  # still down: nothing changes, says so
    assert r.json()["extractor_down"] is True and r.json()["reread"] == [] and r.json()["left"] == 1

    extractor.answer = extracted()
    r = client.post("/v1/ops/retry-extraction", headers=ops())
    assert r.status_code == 200 and r.json()["reread"] == [{"invoice_id": missed["id"], "status": "VALIDATED"}]
    after = client.get(f"/invoices/{missed['id']}", headers=as_user(ACCOUNTANT_1)).json()
    assert after["vendor_id"] == NILE_SUPPLY and after["extraction_issues"] == []
    assert gateway.events[-1]["action"] == "invoice_reread"
    assert client.post("/v1/ops/retry-extraction", headers=ops()).json()["waiting"] == 0  # nothing left to do


def test_retry_keeps_the_same_checks_as_an_upload(client, extractor):  # noqa: F811
    extractor.answer = None
    missed = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]["id"]
    # read again, the invoice asks to be paid into an account the vendor does not have
    extractor.answer = extracted(iban="EG630003000000000000555000111")
    (row,) = client.post("/v1/ops/retry-extraction", headers=ops()).json()["reread"]
    assert row == {"invoice_id": missed, "status": "FLAGGED"}


def failed(*codes):
    """The extractor's answer when it read the text but gave no fields (or its AI was down)."""
    return ExtractResponse(status="NEEDS-REVIEW", data=None, issue_codes=list(codes), ocr_confidence=0.8)


def test_extraction_failed_is_read_again_once_then_left_for_a_person(client, extractor):  # noqa: F811
    """Invoice 721 (09/12): text read, AI gave no fields -> EXTRACTION_FAILED; the retry used to skip it for ever."""
    extractor.answer = failed("EXTRACTION_FAILED")
    inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
    assert inv["status"] == "NEEDS-REVIEW" and inv["extraction_issues"] == ["EXTRACTION_FAILED"]

    r = client.post("/v1/ops/retry-extraction", headers=ops()).json()  # fails again: marked, not retried again
    assert r["reread"] == [{"invoice_id": inv["id"], "status": "NEEDS-REVIEW"}]
    after = client.get(f"/invoices/{inv['id']}", headers=as_user(ACCOUNTANT_1)).json()
    assert after["extraction_issues"] == ["EXTRACTION_FAILED", "REREAD_FAILED"]
    calls = extractor.calls
    assert client.post("/v1/ops/retry-extraction", headers=ops()).json()["waiting"] == 0
    assert extractor.calls == calls  # no more paid AI calls for a file that fails twice


def test_extraction_failed_that_works_the_second_time_is_validated(client, extractor):  # noqa: F811
    extractor.answer = failed("EXTRACTION_FAILED")
    inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]["id"]
    extractor.answer = extracted()
    assert client.post("/v1/ops/retry-extraction", headers=ops()).json()["reread"] == [
        {"invoice_id": inv, "status": "VALIDATED"}]


def test_ai_still_down_stops_the_run_and_keeps_the_invoice(client, extractor):  # noqa: F811
    extractor.answer = failed("LLM_UNAVAILABLE")
    inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]["id"]
    r = client.post("/v1/ops/retry-extraction", headers=ops()).json()
    assert r["extractor_down"] is True and r["reread"] == [] and r["left"] == 1
    assert client.get(f"/invoices/{inv}", headers=as_user(ACCOUNTANT_1)).json()["extraction_issues"] == [
        "LLM_UNAVAILABLE"]  # unchanged: tried again next run, no limit (nothing was wrong with the file)


def test_unreadable_image_is_not_retried(client, extractor):  # noqa: F811
    extractor.answer = failed("OCR_FAILED")
    upload(client, as_user(ACCOUNTANT_1))
    assert client.post("/v1/ops/retry-extraction", headers=ops()).json()["waiting"] == 0


def test_a_receipt_read_again_is_still_paid_to_the_employee(client, extractor):  # noqa: F811
    """The shop name on a receipt must not be matched to a company vendor when it is read again."""
    extractor.answer = None  # down when the employee sent the receipt
    r = client.post("/reimbursements", headers=as_user(ACCOUNTANT_1), data={"note": "lunch"},
                    files={"file": ("receipt.png", b"PNG receipt photo", "image/png")})
    inv = r.json()["invoice"]["invoice"]["id"]
    extractor.answer = extracted(vendor="Nile Supply Co.")  # the shop's name is also a real vendor's name
    (row,) = client.post("/v1/ops/retry-extraction", headers=ops()).json()["reread"]
    after = client.get(f"/invoices/{inv}", headers=as_user(ACCOUNTANT_1)).json()
    assert after["vendor_id"] != NILE_SUPPLY and after["vendor_id"] is None  # no payee account yet
    assert "NO_REIMBURSEMENT_ACCOUNT" in after["extraction_issues"] and "UNKNOWN_VENDOR" not in after["extraction_issues"]


def test_a_long_run_stops_starting_new_files_before_n8n_gives_up(client, extractor, monkeypatch):  # noqa: F811
    """n8n waits 300 s; after the time budget the rest wait for the next run (no second call while one runs)."""
    extractor.answer = None
    for i in range(3):
        upload(client, as_user(ACCOUNTANT_1), content=f"%PDF slow {i}".encode())
    monkeypatch.setenv("RETRY_BUDGET_S", "-1")  # already over budget after the first check: nothing is started
    extractor.answer = extracted()
    r = client.post("/v1/ops/retry-extraction", headers=ops()).json()
    assert r["reread"] == [] and r["left"] == 3 and r["extractor_down"] is False
