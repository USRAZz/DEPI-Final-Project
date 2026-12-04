"""Signed decision events to n8n (app/notify.py, n8n/README.md contract 2)."""
import hashlib
import hmac
import json

import pytest
from app import notify
from app.store import ACCOUNTANT_1, APPROVER_USER, NILE_SUPPLY, PR_187, SAFWA
from tests.test_api import approve, as_user, client, execute, gateway, store  # noqa: F401 (fixtures)
from tests.test_mvp import extractor, new_invoice, proposal  # noqa: F401 (fixtures)

SECRET = "s" * 40


@pytest.fixture
def sent(monkeypatch):
    """Notifications on, delivered at once instead of on a thread; returns what n8n would receive."""
    monkeypatch.setenv("N8N_DECISION_WEBHOOK_URL", "http://n8n.test/webhook/securefin/decision-events")
    monkeypatch.setenv("N8N_WEBHOOK_HMAC_SECRET", SECRET)
    received = []

    class Now:
        def __init__(self, target, args, **_):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(notify.threading, "Thread", Now)
    monkeypatch.setattr(notify, "_deliver", lambda url, secret, body: received.append(json.loads(body)))
    return received


def test_off_until_the_url_and_a_long_secret_are_set(monkeypatch):
    monkeypatch.delenv("N8N_DECISION_WEBHOOK_URL", raising=False)
    assert notify.send("hold", 1, payment_request_id=5) is None
    monkeypatch.setenv("N8N_DECISION_WEBHOOK_URL", "http://n8n.test/x")
    monkeypatch.setenv("N8N_WEBHOOK_HMAC_SECRET", "too-short")
    assert notify.send("hold", 1, payment_request_id=5) is None


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://n8n.test/x", "n8n:5678/webhook", " "])
def test_only_an_http_url_is_ever_opened(monkeypatch, url):
    monkeypatch.setenv("N8N_DECISION_WEBHOOK_URL", url)
    monkeypatch.setenv("N8N_WEBHOOK_HMAC_SECRET", SECRET)
    assert notify.configured() is None
    monkeypatch.setenv("N8N_DECISION_WEBHOOK_URL", "HTTPS://n8n.test/x")
    assert notify.configured() == ("HTTPS://n8n.test/x", SECRET)


def test_signature_matches_the_n8n_reference():
    body, ts = b'{"a": 1}', "1767225600"
    want = hmac.new(SECRET.encode(), b"1767225600." + body, hashlib.sha256).hexdigest()
    assert notify.sign(SECRET, ts, body) == f"sha256={want}"


def test_unknown_type_and_a_dead_n8n_never_raise(sent, monkeypatch):
    assert notify.send("approved", 1, payment_request_id=5) is None
    monkeypatch.setattr(notify, "_deliver", lambda *a: (_ for _ in ()).throw(OSError("down")))
    assert notify.send("hold", 1, payment_request_id=5) is None  # logged, request carries on


def test_reason_texts_become_codes_without_amounts():
    texts = ["high risk score 82: two approvers required", "amount above dual-approval threshold"]
    assert notify.hold_codes(texts, ["DUPLICATE_INVOICE", "X", "Y"]) == [
        "HIGH_RISK_SCORE", "AMOUNT_ABOVE_DUAL_APPROVAL_THRESHOLD", "DUPLICATE_INVOICE"]
    assert notify.block_codes(["maker-checker: the creator is among the approvers"]) == ["MAKER_CHECKER"]
    assert notify.block_codes(["something new"]) == ["EXECUTION_REFUSED"]


def test_a_one_approver_request_sends_nothing(client, sent, new_invoice):  # noqa: F811
    r = client.post("/payments/propose", headers=as_user(ACCOUNTANT_1), json=proposal(new_invoice, NILE_SUPPLY, "1900"))
    assert r.status_code == 201 and sent == []


def test_hold_then_second_approval(client, sent, gateway, new_invoice):  # noqa: F811
    gateway.risk_score = 82
    r = client.post("/payments/propose", headers=as_user(ACCOUNTANT_1), json=proposal(new_invoice, NILE_SUPPLY, "1900"))
    assert r.status_code == 201, r.text
    request_id = r.json()["payment_request"]["request"]["id"]
    (event,) = sent
    assert event["event_type"] == "hold" and event["payment_request_id"] == request_id
    assert "HIGH_RISK_SCORE" in event["reasons"] and "1900" not in json.dumps(event)  # codes, never the amount
    assert approve(client, request_id, APPROVER_USER).status_code == 201
    assert sent[-1]["event_type"] == "needs_second_approval" and sent[-1]["payment_request_id"] == request_id


def test_bank_change_sends_bank_change_pending(client, sent):  # noqa: F811
    r = client.post(f"/vendors/{SAFWA}/bank-accounts", headers=as_user(ACCOUNTANT_1),
                    json={"bank_name": "CIB", "iban": "EG630003000000000000555000111"})
    assert r.status_code == 201
    (event,) = sent
    assert event["event_type"] == "bank_change_pending" and event["vendor_id"] == SAFWA and event["expires_at"]
    assert "555000111" not in json.dumps(event)  # never the IBAN


def test_refused_execution_sends_block(client, sent):  # noqa: F811
    approve(client, PR_187, APPROVER_USER)  # one of the two approvals it needs
    assert execute(client, PR_187, ACCOUNTANT_1).status_code == 409
    assert sent[-1]["event_type"] == "block" and sent[-1]["payment_request_id"] == PR_187
    assert sent[-1]["reasons"] == ["NOT_ENOUGH_APPROVALS"]
