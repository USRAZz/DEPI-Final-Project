"""n8n's operations endpoints (app/ops.py): counts for reminders and the digest, and the extraction retry."""
import json

import pytest
from app.store import ACCOUNTANT_1, NILE_SUPPLY, OTHER, PR_187, SAHARA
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
