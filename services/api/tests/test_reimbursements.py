"""Expense reimbursement: a receipt read like any invoice, paid to the employee only through the normal controls."""
import pytest
from app.store import ACCOUNTANT_1, ACCOUNTANT_2, ADMIN_USER, APPROVER_USER, SAFWA, VIEWER
from tests.test_mvp import as_user, client, extracted, extractor, gateway, store  # noqa: F401 - fixtures

PHOTO = b"\x89PNG\r\n\x1a\n receipt photo bytes"
IBAN = "EG380019000500000000263180002"
CHECKS = {"checks": {"calledKnownNumber": True, "voiceConfirmed": True, "bankLetter": True}}


@pytest.fixture(autouse=True)
def no_hold(monkeypatch):
    monkeypatch.setenv("VENDOR_CHANGE_HOLD_HOURS", "0")


def claim(client, who, content=PHOTO, note="taxi to the client"):  # noqa: F811
    return client.post("/reimbursements", headers=as_user(who), data={"note": note},
                       files={"file": ("receipt.png", content, "image/png")})


def payee(client, who, iban=IBAN):  # noqa: F811
    return client.post("/me/reimbursement-account", headers=as_user(who), json={"bank_name": "NBE", "iban": iban})


def proposal(invoice_id, vendor_id, amount="1900.00"):
    return {"tool": "create_payment_request", "rationale": "expense claim",
            "params": {"invoice_id": invoice_id, "vendor_id": vendor_id, "amount": amount, "currency": "EGP"}}


def test_full_claim_is_paid_to_the_employee_through_the_usual_controls(client, extractor):  # noqa: F811
    extractor.answer = extracted(vendor="Cairo Taxi", number="T-77", amount="1900.00")
    r = claim(client, ACCOUNTANT_1)
    assert r.status_code == 201, r.text
    first = r.json()
    inv = first["invoice"]["invoice"]
    assert inv["vendor_id"] is None and inv["extraction_issues"] == ["NO_REIMBURSEMENT_ACCOUNT"]
    assert first["employee"]["id"] == ACCOUNTANT_1 and first["claim"]["note"] == "taxi to the client"
    assert "UNKNOWN_VENDOR" not in inv["extraction_issues"]  # the shop is not a company vendor: never matched

    r = payee(client, ACCOUNTANT_1)
    assert r.status_code == 201, r.text
    vendor_id = r.json()["vendor_id"]
    assert r.json()["account"]["proposed"]["status"] == "on_hold" and r.json()["account"]["current"] is None
    linked = client.get(f"/invoices/{inv['id']}/view", headers=as_user(ACCOUNTANT_1)).json()["invoice"]
    assert linked["vendor_id"] == vendor_id and linked["extraction_issues"] == []

    # the account is payable only after a second person confirms it
    assert client.post("/payments/propose", headers=as_user(ACCOUNTANT_2),
                       json=proposal(inv["id"], vendor_id)).status_code == 409
    assert client.post(f"/vendors/{vendor_id}/bank-change/confirm", headers=as_user(ACCOUNTANT_1),
                       json=CHECKS).status_code == 403  # Sara is not an approver (and asked for it)
    assert client.post(f"/vendors/{vendor_id}/bank-change/confirm", headers=as_user(APPROVER_USER),
                       json=CHECKS).status_code == 200

    # never on her own claim; another accountant proposes, and only to her account
    assert client.post("/payments/propose", headers=as_user(ACCOUNTANT_1),
                       json=proposal(inv["id"], vendor_id)).status_code == 403
    assert client.post("/payments/propose", headers=as_user(ACCOUNTANT_2),
                       json=proposal(inv["id"], SAFWA)).status_code == 409
    r = client.post("/payments/propose", headers=as_user(ACCOUNTANT_2), json=proposal(inv["id"], vendor_id))
    assert r.status_code == 201, r.text
    request_id = r.json()["payment_request"]["request"]["id"]
    assert client.post(f"/payment-requests/{request_id}/approvals", headers=as_user(APPROVER_USER),
                       json={"approved": True}).status_code == 201
    mine = client.get("/reimbursements?mine=true", headers=as_user(ACCOUNTANT_1)).json()
    assert [c["payment_status"] for c in mine] == ["PENDING_APPROVAL"]


def test_the_employee_cannot_review_approve_or_pay_their_own_claim(client, extractor):  # noqa: F811
    extractor.answer = extracted(vendor="Office Mart", number="OM-1", amount="500.00")
    inv = claim(client, APPROVER_USER).json()["invoice"]["invoice"]
    vendor_id = payee(client, APPROVER_USER).json()["vendor_id"]
    assert client.post(f"/vendors/{vendor_id}/bank-change/confirm", headers=as_user(ADMIN_USER), json=CHECKS).status_code == 200
    request_id = client.post("/payments/propose", headers=as_user(ACCOUNTANT_1),
                             json=proposal(inv["id"], vendor_id, "500.00")).json()["payment_request"]["request"]["id"]
    r = client.post(f"/payment-requests/{request_id}/approvals", headers=as_user(APPROVER_USER), json={"approved": True})
    assert r.status_code == 403 and "own expense claim" in r.text
    r = client.post(f"/payment-requests/{request_id}/execute", headers=as_user(APPROVER_USER))
    assert r.status_code == 403
    claimed_by_karim = claim(client, ADMIN_USER, content=PHOTO + b"2").json()["invoice"]["invoice"]["id"]
    r = client.post(f"/invoices/{claimed_by_karim}/review", headers=as_user(ADMIN_USER), json={"action": "reject"})
    assert r.status_code == 403 and "own expense claim" in r.text


def test_anyone_can_claim_and_sees_only_their_own(client, extractor):  # noqa: F811
    assert claim(client, VIEWER).status_code == 201
    assert claim(client, ACCOUNTANT_1, content=PHOTO + b"other").status_code == 201
    assert len(client.get("/reimbursements", headers=as_user(VIEWER)).json()) == 1
    assert len(client.get("/reimbursements", headers=as_user(ADMIN_USER)).json()) == 2  # finance sees all
    assert claim(client, VIEWER).status_code == 409  # the same receipt twice


def test_a_second_pending_change_is_refused(client):  # noqa: F811
    assert payee(client, ACCOUNTANT_1).status_code == 201
    assert payee(client, ACCOUNTANT_1, "EG030010000000000100012345678").status_code == 409
    assert client.get("/me/reimbursement-account", headers=as_user(ACCOUNTANT_2)).json() == {"vendor_id": None,
                                                                                    "account": None}
