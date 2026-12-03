from datetime import UTC, datetime, timedelta

import app.main as main
import pytest
from app.audit_log import InMemoryAuditLog
from fastapi.testclient import TestClient

client = TestClient(main.app)
PROPOSE = "/v1/bank-changes/propose"


@pytest.fixture(autouse=True)
def audit(monkeypatch):
    log = InMemoryAuditLog()
    monkeypatch.setattr(main, "AUDIT_LOG", log)
    return log


def propose_body(role="accountant", company_id=1, user_id=7):
    return {"user_id": user_id, "role": role, "company_id": company_id, "vendor_id": 3, "bank_account_id": 5}


def review_body(**kw):
    base = {"bank_account_id": 5, "vendor_id": 3, "company_id": 1, "reviewer_id": 10, "reviewer_role": "approver",
            "approve": True, "requested_by": 7, "account_status": "on_hold",
            "account_hold_until": (datetime.now(UTC) - timedelta(minutes=1)).isoformat()}
    return {**base, **kw}


def test_propose_returns_a_48_hour_hold_and_is_audited(audit):
    r = client.post(PROPOSE, json=propose_body())
    assert r.status_code == 200
    body = r.json()
    assert body["decision"] == "PENDING_APPROVAL" and body["new_status"] == "on_hold"
    hold = datetime.fromisoformat(body["hold_until"])
    assert timedelta(hours=47, minutes=59) < hold - datetime.now(UTC) <= timedelta(hours=48)
    [entry] = audit.entries(1)
    assert entry.action == "bank_change_propose" and entry.decision == "PENDING_APPROVAL"
    assert entry.parameters["bank_account_id"] == 5 and entry.user_id == 7


def test_blocked_proposal_is_audited_too(audit):
    r = client.post(PROPOSE, json=propose_body(role="viewer"))
    assert r.json()["decision"] == "BLOCK"
    assert audit.entries(1)[0].decision == "BLOCK"


def test_review_confirm_allowed_and_audited(audit):
    r = client.post("/v1/bank-changes/5/review", json=review_body())
    assert r.status_code == 200 and r.json()["decision"] == "ALLOW" and r.json()["new_status"] == "verified"
    [entry] = audit.entries(1)
    assert entry.action == "bank_change_review" and entry.user_id == 10 and entry.parameters["requested_by"] == 7


def test_review_by_proposer_is_blocked_and_audited(audit):
    r = client.post("/v1/bank-changes/5/review", json=review_body(reviewer_id=7))
    assert r.json()["decision"] == "BLOCK" and r.json()["new_status"] is None
    assert audit.entries(1)[0].decision == "BLOCK"


def test_review_before_hold_ends_is_blocked():
    soon = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    assert client.post("/v1/bank-changes/5/review", json=review_body(account_hold_until=soon)).json()["decision"] == "BLOCK"


def test_path_and_body_account_must_match(audit):
    r = client.post("/v1/bank-changes/6/review", json=review_body())
    assert r.status_code == 422 and audit.entries(1) == []


def test_unknown_role_or_missing_fields_are_rejected_by_validation():
    assert client.post(PROPOSE, json=propose_body(role="superuser")).status_code == 422
    assert client.post(PROPOSE, json={"user_id": 7}).status_code == 422


def test_audit_trail_covers_the_whole_change_and_the_chain_holds(audit):
    client.post(PROPOSE, json=propose_body())
    client.post("/v1/bank-changes/5/review", json=review_body(reviewer_id=7))   # blocked: same person
    client.post("/v1/bank-changes/5/review", json=review_body())                # confirmed
    entries = audit.entries(1)
    assert [e.decision for e in entries] == ["PENDING_APPROVAL", "BLOCK", "ALLOW"]
    assert audit.verify(1) is None


def test_audit_never_contains_an_iban(audit):
    client.post(PROPOSE, json=propose_body())
    assert "EG" not in str([e.model_dump() for e in audit.entries(1)]).replace("EGP", "")
