"""MVP items from the review (27 Nov): JWT sign-in, invoice upload, proposal -> payment request, bank CSV, computed
dashboard, users and roles, vendor directory and bank changes, audit screens. Every test runs on the in-memory store
and on SQLite (and on PostgreSQL with TEST_DATABASE_URL), like test_api.py."""
import csv
import io
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import jwt
import pytest
from app import invoices as invoices_module
from app.main import create_app
from app.passwords import DEMO_PASSWORD, hash_password, verify_password
from app.store import (
    ACC_NOUR_NEW,
    ACC_NOUR_OLD,
    ACC_PIONEERS,
    ACCOUNTANT_1,
    ACCOUNTANT_2,
    ADMIN_USER,
    APPROVER_USER,
    INV_0371,
    INV_0412,
    NILE_SUPPLY,
    NOUR,
    OUTSIDER,
    PIONEERS,
    SAFWA,
    VIEWER,
    seeded_store,
)
from fastapi.testclient import TestClient
from securefin_contracts import BankAccountStatus, ExtractResponse, InvoiceData, InvoiceStatus
from tests.fakes import DownGateway, FakeGateway, sql_store_with_sample_data
from tests.test_api import POSTGRES_URL


@pytest.fixture(params=["memory", "sqlite", pytest.param("postgres", marks=pytest.mark.skipif(
    not POSTGRES_URL, reason="set TEST_DATABASE_URL to also run on PostgreSQL"))])
def store(request):
    if request.param == "memory":
        return seeded_store()
    return sql_store_with_sample_data(POSTGRES_URL if request.param == "postgres" else None)


@pytest.fixture
def gateway(store):
    return FakeGateway(store)


@pytest.fixture
def client(store, gateway):
    return TestClient(create_app(store=store, gateway=gateway))


def login(client, email, password=DEMO_PASSWORD):
    r = client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def as_user(user_id):
    return {"X-User-Id": str(user_id)}


# ---- passwords ----------------------------------------------------------------------------------------------------

def test_password_hash_round_trip_and_bad_input():
    stored = hash_password("Abc12345!")
    assert stored.startswith("pbkdf2_sha256$") and "Abc12345!" not in stored
    assert verify_password("Abc12345!", stored)
    assert not verify_password("abc12345!", stored)
    assert not verify_password("x", None) and not verify_password("x", "garbage") and not verify_password("", stored)


# ---- JWT sign-in (item 3) ------------------------------------------------------------------------------------------

class TestLogin:
    def test_login_returns_a_jwt_with_user_company_and_role(self, client):
        r = client.post("/auth/login", json={"email": "accountant1@example.com", "password": DEMO_PASSWORD})
        assert r.status_code == 200
        body = r.json()
        claims = jwt.decode(body["access_token"], options={"verify_signature": False})
        assert claims["sub"] == str(ACCOUNTANT_1) and claims["company_id"] == 1 and claims["role"] == "accountant"
        assert body["user"]["id"] == ACCOUNTANT_1 and body["token_type"] == "bearer"

    def test_the_token_signs_the_user_in(self, client):
        assert client.get("/me", headers=login(client, "approver@example.com")).json()["id"] == APPROVER_USER

    def test_email_is_case_insensitive(self, client):
        assert client.get("/me", headers=login(client, "  Admin@Example.com ")).json()["id"] == ADMIN_USER

    @pytest.mark.parametrize("body", [{"email": "accountant1@example.com", "password": "wrong-password1"},
                                      {"email": "nobody@example.com", "password": DEMO_PASSWORD}])
    def test_wrong_credentials_get_one_message(self, client, body):
        r = client.post("/auth/login", json=body)
        assert r.status_code == 401 and r.json()["detail"] == "wrong e-mail or password"

    def test_a_tampered_token_is_refused(self, client):
        token = login(client, "viewer@example.com")["Authorization"].split()[1]
        claims = jwt.decode(token, options={"verify_signature": False})
        forged = jwt.encode({**claims, "sub": str(ADMIN_USER), "role": "admin"}, "guessed-secret-that-is-long-enough-0001", algorithm="HS256")
        assert client.get("/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401

    def test_an_expired_token_is_refused(self, client, monkeypatch):
        from app import auth
        claims = {"sub": str(ACCOUNTANT_1), "company_id": 1, "role": "accountant", "iat": 1, "exp": int(time.time()) - 10}
        token = jwt.encode(claims, auth._secret(), algorithm="HS256")
        assert client.get("/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    def test_the_stored_role_wins_over_the_token(self, client, store):
        headers = login(client, "accountant2@example.com")
        store.update_user(ACCOUNTANT_2, role="viewer")
        assert client.get("/me", headers=headers).json()["role"] == "viewer"

    def test_a_deactivated_user_is_signed_out(self, client, store):
        headers = login(client, "accountant2@example.com")
        store.update_user(ACCOUNTANT_2, is_active=False)
        assert client.get("/me", headers=headers).status_code == 401
        assert client.post("/auth/login", json={"email": "accountant2@example.com", "password": DEMO_PASSWORD}).status_code == 401

    def test_not_a_bearer_header_is_refused(self, client):
        assert client.get("/me", headers={"Authorization": "Basic a2FyaW06eA=="}).status_code == 401

    def test_on_vercel_without_a_secret_login_is_closed(self, client, monkeypatch):
        monkeypatch.setenv("VERCEL", "1")
        monkeypatch.delenv("JWT_SECRET", raising=False)
        r = client.post("/auth/login", json={"email": "accountant1@example.com", "password": DEMO_PASSWORD})
        assert r.status_code == 503

    def test_on_vercel_the_dev_login_is_off_but_jwt_works(self, client, monkeypatch):
        monkeypatch.setenv("VERCEL", "1")
        monkeypatch.setenv("JWT_SECRET", "s" * 40)
        monkeypatch.delenv("DEV_LOGIN", raising=False)
        assert client.get("/me", headers=as_user(ADMIN_USER)).status_code == 401
        assert client.get("/me", headers=login(client, "admin@example.com")).json()["id"] == ADMIN_USER

    def test_password_change(self, client):
        headers = login(client, "accountant1@example.com")
        r = client.post("/me/password", headers=headers,
                        json={"current_password": "nope-nope1", "new_password": "NewPass#2026"})
        assert r.status_code == 403
        r = client.post("/me/password", headers=headers,
                        json={"current_password": DEMO_PASSWORD, "new_password": "NewPass#2026"})
        assert r.status_code == 204
        assert client.post("/auth/login", json={"email": "accountant1@example.com", "password": DEMO_PASSWORD}).status_code == 401
        login(client, "accountant1@example.com", "NewPass#2026")

    def test_language_preference_is_saved(self, client):
        headers = login(client, "accountant1@example.com")
        assert client.patch("/me", headers=headers, json={"language": "en"}).json()["language"] == "en"
        assert client.get("/me", headers=headers).json()["language"] == "en"


class TestSignup:
    BODY = {"company_name": "Nile Foods", "full_name": "Hala Samir", "email": "hala@nilefoods.example",
            "password": "Strong#Pass1", "language": "en"}

    def test_signup_creates_a_company_and_its_admin(self, client):
        r = client.post("/auth/signup", json=self.BODY)
        assert r.status_code == 201
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        me = client.get("/me", headers=headers).json()
        assert me["role"] == "admin" and me["company_id"] not in (1, 2)
        assert client.get("/company", headers=headers).json()["name"] == "Nile Foods"
        # a new company sees nothing of the sample company
        assert client.get("/invoices", headers=headers).json() == []
        assert client.get("/dashboard", headers=headers).json()["pending_count"] == 0

    def test_same_email_twice_is_refused(self, client):
        assert client.post("/auth/signup", json=self.BODY).status_code == 201
        assert client.post("/auth/signup", json=self.BODY).status_code == 409
        assert client.post("/auth/signup", json={**self.BODY, "email": "accountant1@example.com"}).status_code == 409

    def test_weak_password_is_refused(self, client):
        assert client.post("/auth/signup", json={**self.BODY, "password": "12345678"}).status_code == 422

    def test_signup_can_be_closed(self, client, monkeypatch):
        monkeypatch.setenv("SIGNUP_ENABLED", "0")
        assert client.post("/auth/signup", json=self.BODY).status_code == 403


# ---- users, invitations, roles (item 8) ------------------------------------------------------------------------------

class TestUsers:
    def test_admin_lists_only_own_company(self, client):
        ids = {u["id"] for u in client.get("/users", headers=as_user(ADMIN_USER)).json()}
        assert ADMIN_USER in ids and OUTSIDER not in ids

    @pytest.mark.parametrize("who", [APPROVER_USER, ACCOUNTANT_1, VIEWER])
    def test_only_admin_manages_users(self, client, who):
        assert client.get("/users", headers=as_user(who)).status_code == 403
        assert client.post("/users/invite", headers=as_user(who),
                           json={"email": "x@example.com", "full_name": "X Y", "role": "viewer"}).status_code == 403

    def test_invite_then_sign_in_with_the_temporary_password(self, client, gateway):
        r = client.post("/users/invite", headers=as_user(ADMIN_USER),
                        json={"email": "hala@example.com", "full_name": "Hala", "role": "approver"})
        assert r.status_code == 201
        body = r.json()
        assert body["user"]["role"] == "approver" and body["user"]["company_id"] == 1
        headers = login(client, "hala@example.com", body["temporary_password"])
        assert client.get("/me", headers=headers).json()["role"] == "approver"
        assert gateway.events[-1]["action"] == "user_invite"

    def test_invite_with_a_used_email_is_refused(self, client):
        r = client.post("/users/invite", headers=as_user(ADMIN_USER),
                        json={"email": "approver@example.com", "full_name": "Approver 2", "role": "viewer"})
        assert r.status_code == 409

    def test_change_role_and_deactivate(self, client):
        assert client.patch(f"/users/{VIEWER}", headers=as_user(ADMIN_USER), json={"role": "accountant"}).json()["role"] \
            == "accountant"
        assert client.patch(f"/users/{VIEWER}", headers=as_user(ADMIN_USER), json={"is_active": False}).json()["is_active"] \
            is False
        assert client.get("/me", headers=as_user(VIEWER)).status_code == 401

    def test_admin_cannot_demote_self_or_touch_other_companies(self, client):
        assert client.patch(f"/users/{ADMIN_USER}", headers=as_user(ADMIN_USER), json={"role": "viewer"}).status_code == 403
        assert client.patch(f"/users/{OUTSIDER}", headers=as_user(ADMIN_USER), json={"role": "viewer"}).status_code == 404


# ---- invoice upload (item 1) ---------------------------------------------------------------------------------------

PDF = b"%PDF-1.4 sample invoice bytes"


def extracted(status="VALIDATED", issues=(), vendor="Nile Supply Co.", number="CN-77", amount="1900.00", iban=None):
    data = InvoiceData(vendor=vendor, invoice_no=number, date="2026-11-20", amount=Decimal(amount), iban=iban,
                       field_confidence={"vendor": 0.95, "amount": 0.9})
    return ExtractResponse(status=status, data=data, issue_codes=list(issues), ocr_confidence=0.91, category="it")


@pytest.fixture
def extractor(monkeypatch):
    """Replaces the HTTP call to services/extractor; set .answer to what it should return (None = down)."""
    class Fake:
        answer = extracted()
        calls = 0

    def fake(body, suffix, content_type):
        Fake.calls += 1
        return Fake.answer

    monkeypatch.setattr(invoices_module, "_extract", fake)
    return Fake


def upload(client, headers, content=PDF, name="invoice.pdf", **form):
    return client.post("/v1/invoices/upload", headers=headers, files={"file": (name, content, "application/pdf")},
                       data=form)


class TestUpload:
    def test_upload_stores_the_extractor_result(self, client, extractor, gateway):
        r = upload(client, as_user(ACCOUNTANT_1))
        assert r.status_code == 201, r.text
        inv = r.json()["invoice"]
        assert inv["status"] == "VALIDATED" and inv["vendor_id"] == NILE_SUPPLY and inv["category"] == "it"
        assert inv["fields"]["invoice_no"] == "CN-77" and inv["ocr_confidence"] == 0.91
        assert inv["file_sha256"] and inv["source"] == "upload" and inv["uploaded_by"] == ACCOUNTANT_1
        assert r.json()["vendor"]["name"] == "شركة النيل للتوريدات / Nile Supply Co."  # matched on the English part
        assert gateway.events[-1]["action"] == "invoice_upload"

    def test_same_file_twice_is_refused(self, client, extractor):
        first = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]["id"]
        r = upload(client, as_user(ADMIN_USER), name="again.pdf")
        assert r.status_code == 409 and r.json()["detail"]["invoice_id"] == first
        assert extractor.calls == 1  # refused before the extractor runs

    def test_the_file_is_kept_for_the_review_page(self, client, extractor):
        """Stored with the invoice (database), not on one server's disk: every instance can show it."""
        inv = upload(client, as_user(ACCOUNTANT_1)).json()
        assert inv["has_file"] is True
        r = client.get(f"/invoices/{inv['invoice']['id']}/file", headers=as_user(APPROVER_USER))
        assert r.status_code == 200 and r.content == PDF
        assert r.headers["content-type"] == "application/pdf" and r.headers["x-content-type-options"] == "nosniff"
        assert client.get(f"/invoices/{inv['invoice']['id']}/file", headers=as_user(OUTSIDER)).status_code == 404

    def test_uploading_again_restores_a_lost_file(self, client, store, extractor):
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        if hasattr(store, "files"):
            store.files.clear()
        else:
            from app.db import InvoiceFileRow
            with store._session.begin() as s:
                s.query(InvoiceFileRow).delete()
        assert client.get(f"/invoices/{inv['id']}/file", headers=as_user(ACCOUNTANT_1)).status_code == 404
        assert upload(client, as_user(ACCOUNTANT_1)).status_code == 409
        assert client.get(f"/invoices/{inv['id']}/file", headers=as_user(ACCOUNTANT_1)).content == PDF

    def test_every_sample_invoice_has_its_file(self, client):
        """The sample invoices come with a generated PDF whose sha256 is the invoice's file hash."""
        import hashlib
        rows = client.get("/invoices", headers=as_user(ACCOUNTANT_1)).json()
        ids = [(r.get("invoice") or r)["id"] for r in (rows if isinstance(rows, list) else rows["items"])]
        assert len(ids) == 7  # 371, 381, 382, 412, 415, 416, 417
        for invoice_id in ids:
            view = client.get(f"/invoices/{invoice_id}/view", headers=as_user(ACCOUNTANT_1)).json()
            assert view["has_file"], invoice_id
            r = client.get(f"/invoices/{invoice_id}/file", headers=as_user(ACCOUNTANT_1))
            assert r.content.startswith(b"%PDF-") and r.headers["content-type"] == "application/pdf"
            assert hashlib.sha256(r.content).hexdigest() == view["invoice"]["file_sha256"]

    def test_same_file_in_another_company_is_fine(self, client, extractor):
        assert upload(client, as_user(ACCOUNTANT_1)).status_code == 201
        assert upload(client, as_user(OUTSIDER)).status_code == 201

    def test_hidden_instructions_keep_it_in_review(self, client, extractor):
        extractor.answer = extracted(status="VALIDATED", issues=["SUSPICIOUS_INSTRUCTIONS"])
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        assert inv["status"] == "NEEDS-REVIEW" and "SUSPICIOUS_INSTRUCTIONS" in inv["extraction_issues"]

    def test_extractor_down_keeps_the_file_for_a_person(self, client, extractor):
        extractor.answer = None
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        assert inv["status"] == "NEEDS-REVIEW" and inv["extraction_issues"] == ["EXTRACTOR_UNAVAILABLE"]

    def test_same_vendor_and_number_is_flagged_as_duplicate(self, client, extractor):
        extractor.answer = extracted(vendor="Safwa Stationery", number="SF-1037", amount="7047.48")
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        assert inv["status"] == "FLAGGED" and inv["duplicate_of"] == INV_0371  # the original, already paid
        assert "POSSIBLE_DUPLICATE" in inv["extraction_issues"]

    def test_an_iban_that_is_not_the_vendors_is_flagged(self, client, extractor):
        extractor.answer = extracted(vendor="Safwa Stationery", number="NP-1", iban="EG630003000000000000555000111")
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        assert inv["status"] == "FLAGGED" and "BANK_ACCOUNT_MISMATCH" in inv["extraction_issues"]

    def test_unknown_vendor_is_noted(self, client, extractor):
        extractor.answer = extracted(vendor="Someone New Ltd")
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        assert inv["vendor_id"] is None and "UNKNOWN_VENDOR" in inv["extraction_issues"]

    @pytest.mark.parametrize("who", [VIEWER, APPROVER_USER])
    def test_viewer_and_approver_cannot_upload(self, client, extractor, who):
        assert upload(client, as_user(who)).status_code == 403

    def test_anonymous_cannot_upload(self, client, extractor):
        assert upload(client, {}).status_code == 401

    @pytest.mark.parametrize(("name", "content", "code"), [("x.exe", PDF, 415), ("x.pdf", b"", 422)])
    def test_bad_files_are_refused(self, client, extractor, name, content, code):
        assert upload(client, as_user(ACCOUNTANT_1), content=content, name=name).status_code == code

    def test_n8n_uploads_with_its_own_token_only_here(self, client, extractor, monkeypatch):
        monkeypatch.setenv("N8N_INTAKE_TOKEN", "n8n-intake-token-for-tests-000000")
        headers = {"X-Service-Token": "n8n-intake-token-for-tests-000000", "X-Company-Id": "1"}
        import hashlib
        r = upload(client, headers, source="email", sender="billing@cairo.net", sha256=hashlib.sha256(PDF).hexdigest())
        assert r.status_code == 201, r.text
        assert r.json()["invoice"]["source"] == "email" and r.json()["invoice"]["uploaded_by"] is None
        # the intake token opens nothing else
        assert client.get("/invoices", headers=headers).status_code == 401
        assert upload(client, {**headers, "X-Service-Token": "wrong"}, content=b"%PDF other").status_code == 401
        assert upload(client, {**headers, "X-Company-Id": "999"}, content=b"%PDF other").status_code == 422

    def test_n8n_token_unset_means_closed(self, client, extractor, monkeypatch):
        monkeypatch.delenv("N8N_INTAKE_TOKEN", raising=False)
        assert upload(client, {"X-Service-Token": "", "X-Company-Id": "1"}).status_code == 401

    @pytest.mark.parametrize("weak", ["123", "change-me-please-this-is-long-enough-0000"])
    def test_weak_n8n_token_means_closed(self, client, extractor, monkeypatch, weak):
        """It uploads into any company: short or placeholder values are refused even when sent back exactly."""
        monkeypatch.setenv("N8N_INTAKE_TOKEN", weak)
        assert upload(client, {"X-Service-Token": weak, "X-Company-Id": "1"}).status_code == 401

    def test_wrong_sha256_from_n8n_is_refused(self, client, extractor):
        assert upload(client, as_user(ACCOUNTANT_1), sha256="0" * 64).status_code == 422


class TestInvoiceReview:
    def test_view_shows_vendor_and_duplicate(self, client):
        body = client.get(f"/invoices/{INV_0412}/view", headers=as_user(ACCOUNTANT_1)).json()
        assert body["vendor"]["name"] == "مكتبة الصفوة / Safwa Stationery" and body["duplicate_of_invoice"]["id"] == 371

    def test_a_duplicate_cannot_be_validated_without_saying_so(self, client):
        r = client.post(f"/invoices/{INV_0412}/review", headers=as_user(ACCOUNTANT_1), json={"action": "validate"})
        assert r.status_code == 409

    def test_not_duplicate_validates_it(self, client, gateway):
        r = client.post(f"/invoices/{INV_0412}/review", headers=as_user(ACCOUNTANT_1), json={"action": "not_duplicate"})
        assert r.status_code == 200
        assert r.json()["invoice"]["status"] == "VALIDATED" and r.json()["invoice"]["duplicate_of"] is None
        assert gateway.events[-1]["action"] == "invoice_review"

    def test_corrections_are_stored_with_full_confidence(self, client, extractor):
        extractor.answer = extracted(issues=["SUSPICIOUS_INSTRUCTIONS"])
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        r = client.post(f"/invoices/{inv['id']}/review", headers=as_user(ADMIN_USER),
                        json={"action": "validate", "fields": {"amount": "1850.00"}})
        assert r.status_code == 200
        fields = r.json()["invoice"]["fields"]
        assert fields["amount"] == "1850.00" and fields["field_confidence"]["amount"] == 1.0

    def test_unreadable_scan_is_entered_by_hand(self, client, extractor):
        extractor.answer = ExtractResponse(status="NEEDS-REVIEW", data=None, issue_codes=["OCR_FAILED"])
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        assert inv["fields"] is None and inv["extraction_issues"] == ["OCR_FAILED"]
        r = client.post(f"/invoices/{inv['id']}/review", headers=as_user(ACCOUNTANT_1),
                        json={"action": "validate", "vendor_id": NILE_SUPPLY,
                              "fields": {"vendor": "Nile Supply Co.", "invoice_no": "SF-1001", "date": "2026-01-05",
                                         "amount": "1425.00", "currency": "EGP"}})
        assert r.status_code == 200, r.text
        assert r.json()["invoice"]["status"] == "VALIDATED" and r.json()["invoice"]["extraction_issues"] == []

    def test_reject(self, client):
        r = client.post(f"/invoices/{INV_0412}/review", headers=as_user(ACCOUNTANT_1), json={"action": "reject"})
        assert r.json()["invoice"]["status"] == "REJECTED"

    def test_viewer_cannot_review(self, client):
        assert client.post(f"/invoices/{INV_0412}/review", headers=as_user(VIEWER),
                           json={"action": "reject"}).status_code == 403


# ---- proposal -> payment request (item 2) -----------------------------------------------------------------------------

def proposal(invoice_id, vendor_id, amount, currency="EGP"):
    return {"tool": "create_payment_request", "rationale": "monthly internet",
            "params": {"invoice_id": invoice_id, "vendor_id": vendor_id, "amount": amount, "currency": currency}}


@pytest.fixture
def new_invoice(client, extractor):
    """A fresh VALIDATED Nile Supply Co. invoice of 1,900 EGP."""
    return upload(client, as_user(ACCOUNTANT_1), content=b"%PDF new cairo net").json()["invoice"]["id"]


class TestPropose:
    def test_creates_a_real_request_on_the_verified_account(self, client, gateway, store, new_invoice):
        r = client.post("/payments/propose", headers=as_user(ACCOUNTANT_1), json=proposal(new_invoice, NILE_SUPPLY, "1900"))
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["decision"]["decision"] == "PENDING_APPROVAL"
        pr = body["payment_request"]
        assert pr["request"]["status"] == "PENDING_APPROVAL" and pr["request"]["creator_id"] == ACCOUNTANT_1
        assert pr["account"]["status"] == "verified" and pr["account"]["vendor_id"] == NILE_SUPPLY
        assert pr["risk"]["score"] == 10
        assert store.invoice_by_id(new_invoice).status == InvoiceStatus.PENDING_APPROVAL
        sent = gateway.sent[-1]
        assert sent.user_id == ACCOUNTANT_1 and sent.role.value == "accountant" and sent.company_id == 1

    def test_each_proposal_has_its_own_request_id(self, client, gateway, extractor):
        ids = []
        for i in range(2):
            inv = upload(client, as_user(ACCOUNTANT_1), content=f"%PDF {i}".encode()).json()["invoice"]["id"]
            client.post("/payments/propose", headers=as_user(ACCOUNTANT_1), json=proposal(inv, NILE_SUPPLY, "1900"))
            ids.append(gateway.sent[-1].request_id)
        assert len(set(ids)) == 2 and all(len(i) == 36 for i in ids)

    def test_block_stores_nothing_and_returns_the_reasons(self, client, store, new_invoice):
        before = len(store.company_requests(1))
        r = client.post("/payments/propose", headers=as_user(VIEWER), json=proposal(new_invoice, NILE_SUPPLY, "1900"))
        assert r.status_code == 403 and "may not call" in r.json()["detail"][0]
        assert len(store.company_requests(1)) == before

    def test_gateway_down_blocks(self, store, new_invoice):
        c = TestClient(create_app(store=store, gateway=DownGateway()))
        r = c.post("/payments/propose", headers=as_user(ACCOUNTANT_1), json=proposal(new_invoice, NILE_SUPPLY, "1900"))
        assert r.status_code == 403 and "gateway unavailable" in r.json()["detail"][0]

    def test_invoice_of_another_vendor_is_refused(self, client, new_invoice):
        r = client.post("/payments/propose", headers=as_user(ACCOUNTANT_1), json=proposal(new_invoice, PIONEERS, "1900"))
        assert r.status_code == 409

    def test_another_currency_than_the_invoice_is_refused(self, client, store, extractor):
        """A 10,000 USD invoice proposed as 10,000 EGP would pass the amount check with one approver."""
        extractor.answer = extracted(amount="10000.00")
        inv = upload(client, as_user(ACCOUNTANT_1), content=b"%PDF usd invoice").json()["invoice"]["id"]
        store.update_invoice(inv, fields={**store.invoice_by_id(inv).fields.model_dump(), "currency": "USD"})
        before = len(store.company_requests(1))
        r = client.post("/payments/propose", headers=as_user(ACCOUNTANT_1),
                        json=proposal(inv, NILE_SUPPLY, "10000", currency="EGP"))
        assert r.status_code == 409 and "invoice currency USD" in r.json()["detail"][0]
        assert len(store.company_requests(1)) == before

    def test_more_than_the_invoice_is_refused(self, client, new_invoice):
        r = client.post("/payments/propose", headers=as_user(ACCOUNTANT_1), json=proposal(new_invoice, NILE_SUPPLY, "19000"))
        assert r.status_code == 409

    def test_second_request_for_the_same_invoice_is_refused(self, client, new_invoice):
        assert client.post("/payments/propose", headers=as_user(ACCOUNTANT_1),
                           json=proposal(new_invoice, NILE_SUPPLY, "1900")).status_code == 201
        assert client.post("/payments/propose", headers=as_user(ADMIN_USER),
                           json=proposal(new_invoice, NILE_SUPPLY, "1900")).status_code == 409

    def test_invoice_in_review_cannot_be_paid(self, client, extractor):
        extractor.answer = extracted(issues=["SUSPICIOUS_INSTRUCTIONS"])
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]["id"]
        assert client.post("/payments/propose", headers=as_user(ACCOUNTANT_1),
                           json=proposal(inv, NILE_SUPPLY, "1900")).status_code == 409

    def test_another_companys_invoice_is_not_found(self, client, new_invoice):
        assert client.post("/payments/propose", headers=as_user(OUTSIDER),
                           json=proposal(new_invoice, NILE_SUPPLY, "1900")).status_code == 404

    def test_unknown_tool_or_bad_params(self, client, new_invoice):
        assert client.post("/payments/propose", headers=as_user(ACCOUNTANT_1),
                           json={"tool": "get_invoices", "params": {}}).status_code == 422
        assert client.post("/payments/propose", headers=as_user(ACCOUNTANT_1),
                           json={"tool": "create_payment_request", "params": {"invoice_id": 1}}).status_code == 422
        # an IBAN in the proposal is not a parameter at all
        bad = proposal(new_invoice, NILE_SUPPLY, "1900")
        bad["params"]["iban"] = "EG630003000000000000555000111"
        assert client.post("/payments/propose", headers=as_user(ACCOUNTANT_1), json=bad).status_code == 422

    def test_list_payment_requests(self, client):
        rows = client.get("/payment-requests", headers=as_user(VIEWER)).json()
        assert {r["request"]["id"] for r in rows} >= {187, 188, 189, 190, 180, 181, 182}
        pending = client.get("/payment-requests", params={"status": "pending_approval"}, headers=as_user(VIEWER)).json()
        assert {r["request"]["id"] for r in pending} == {187, 188, 189, 190}


# ---- full cycle: upload -> propose -> approve -> execute -> bank file (items 1, 2, 4, 5, 7, 10) ----------------------

def test_full_cycle_from_upload_to_bank_file(client, store, gateway, extractor):
    accountant, approver, admin = login(client, "accountant1@example.com"), login(client, "approver@example.com"), \
        login(client, "admin@example.com")
    before = client.get("/dashboard", headers=admin).json()

    extractor.answer = extracted(vendor="Pioneers Equipment", number="AT-900", amount="12500.00")
    inv = upload(client, accountant, content=b"%PDF al amal").json()["invoice"]
    assert inv["status"] == "VALIDATED"
    pr = client.post("/payments/propose", headers=accountant, json=proposal(inv["id"], PIONEERS, "12500")).json()
    pr_id = pr["payment_request"]["request"]["id"]
    assert pr["payment_request"]["approval"]["approvals_required"] == 2  # above the dual-approval limit

    # maker-checker: the creator cannot approve
    assert client.post(f"/payment-requests/{pr_id}/approvals", headers=accountant, json={"approved": True}).status_code == 403
    one = client.post(f"/payment-requests/{pr_id}/approvals", headers=approver, json={"approved": True}).json()
    assert one["approval"]["approvals_received"] == 1
    assert client.post(f"/payment-requests/{pr_id}/execute", headers=accountant).status_code == 409  # one is not enough
    two = client.post(f"/payment-requests/{pr_id}/approvals", headers=admin, json={"approved": True}).json()
    assert two["approval"]["status"] == "APPROVED"

    approved_csv = client.get("/payments/export.csv", params={"status": "approved"}, headers=accountant)
    assert f"PR-{pr_id:04d}" in approved_csv.text

    paid = client.post(f"/payment-requests/{pr_id}/execute", headers=accountant).json()
    assert paid["executed"] is True and paid["request"]["paid_at"]
    assert client.get(f"/invoices/{inv['id']}", headers=accountant).json()["status"] == "PAID_SIMULATED"

    after = client.get("/dashboard", headers=admin).json()
    assert Decimal(after["month_spend"]["amount"]) - Decimal(before["month_spend"]["amount"]) == Decimal("12500")
    assert after["invoices_paid"] == before["invoices_paid"] + 1

    r = client.get("/payments/export.csv", headers=accountant)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text.lstrip("﻿"))))
    row = next(x for x in rows if x["payment_request_id"] == str(pr_id))
    pioneers = store.bank_account(ACC_PIONEERS, 1)
    assert row["vendor"] == "الرواد للأجهزة / Pioneers Equipment" and row["iban"] == pioneers.iban
    assert row["amount"] == "12500.00" and row["reference"] == f"PR-{pr_id:04d}"
    assert gateway.events[-1]["action"] == "payments_export"
    assert any(t["payment_request_id"] == pr_id for t in client.get("/transactions", headers=accountant).json())


class TestExport:
    @pytest.mark.parametrize("who", [VIEWER, APPROVER_USER])
    def test_only_accountant_and_admin(self, client, who):
        assert client.get("/payments/export.csv", headers=as_user(who)).status_code == 403

    def test_paid_sample_rows_and_audit_entry(self, client, gateway):
        r = client.get("/payments/export.csv", headers=as_user(ADMIN_USER))
        rows = list(csv.DictReader(io.StringIO(r.text.lstrip("﻿"))))
        assert {x["payment_request_id"] for x in rows} == {"180", "181", "182"}
        event = gateway.events[-1]
        assert event["action"] == "payments_export" and event["parameters"]["count"] == 3

    def test_no_audit_no_export(self, store):
        c = TestClient(create_app(store=store, gateway=DownGateway()))
        assert c.get("/payments/export.csv", headers=as_user(ADMIN_USER)).status_code == 503

    def test_other_company_exports_nothing_of_ours(self, client):
        r = client.get("/payments/export.csv", headers=as_user(OUTSIDER))
        assert list(csv.DictReader(io.StringIO(r.text.lstrip("﻿")))) == []

    def test_bad_status_param(self, client):
        assert client.get("/payments/export.csv", params={"status": "all"}, headers=as_user(ADMIN_USER)).status_code == 422


# ---- vendor directory and bank change (item 9) ------------------------------------------------------------------------

class TestVendors:
    def test_directory(self, client):
        rows = client.get("/vendors", headers=as_user(VIEWER)).json()
        nour = next(v for v in rows if v["vendor"]["id"] == NOUR)
        assert nour["pending_change"] is True and len(nour["accounts"]) == 2
        safwa = next(v for v in rows if v["vendor"]["id"] == SAFWA)
        assert safwa["paid_total"]["amount"] == "7047.48"

    def test_create_vendor_with_account_starts_on_hold(self, client, gateway):
        r = client.post("/vendors", headers=as_user(ACCOUNTANT_1),
                        json={"name": "Delta Print", "bank_name": "CIB", "iban": "EG380019000500000000263180002"})
        assert r.status_code == 201, r.text
        assert r.json()["accounts"][0]["status"] == "on_hold" and r.json()["pending_change"] is True
        assert client.post("/vendors", headers=as_user(ACCOUNTANT_1), json={"name": "delta print"}).status_code == 409

    def test_bad_iban_is_refused(self, client):
        r = client.post(f"/vendors/{SAFWA}/bank-accounts", headers=as_user(ACCOUNTANT_1),
                        json={"bank_name": "CIB", "iban": "EG000000000000000000000000000"})
        assert r.status_code == 422

    def test_change_request_then_second_person_confirms_after_the_hold(self, client, store, monkeypatch):
        r = client.post(f"/vendors/{SAFWA}/bank-accounts", headers=as_user(ACCOUNTANT_1),
                        json={"bank_name": "CIB", "iban": "EG630003000000000000555000111", "reason": "letter"})
        assert r.status_code == 201 and r.json()["proposed"]["status"] == "on_hold"
        assert client.post(f"/vendors/{SAFWA}/bank-accounts", headers=as_user(ACCOUNTANT_1),
                           json={"bank_name": "CIB", "iban": "EG630003000000000000555000111"}).status_code == 409
        checks = {"checks": {"calledKnownNumber": True, "voiceConfirmed": True, "bankLetter": True}}
        # still on hold
        assert client.post(f"/vendors/{SAFWA}/bank-change/confirm", headers=as_user(APPROVER_USER), json=checks).status_code == 409

    def test_confirm_rules(self, client, store, gateway):
        checks = {"checks": {"calledKnownNumber": True, "voiceConfirmed": True, "bankLetter": True}}
        # the sample change (Al Nour Maintenance) was asked by Accountant 2; its hold ended on 4 Nov
        assert client.post(f"/vendors/{NOUR}/bank-change/confirm", headers=as_user(ACCOUNTANT_1),
                           json=checks).status_code == 403  # accountant
        assert client.post(f"/vendors/{NOUR}/bank-change/confirm", headers=as_user(APPROVER_USER),
                           json={"checks": {"calledKnownNumber": True}}).status_code == 422
        r = client.post(f"/vendors/{NOUR}/bank-change/confirm", headers=as_user(APPROVER_USER), json=checks)
        assert r.status_code == 200, r.text
        assert r.json()["current"]["id"] == ACC_NOUR_NEW and r.json()["proposed"] is None
        assert store.bank_account(ACC_NOUR_OLD, 1).status == BankAccountStatus.REJECTED
        assert store.bank_account(ACC_NOUR_NEW, 1).verified_by == APPROVER_USER
        assert gateway.events[-1]["action"] == "bank_change_confirm"

    def test_requester_cannot_confirm_own_change(self, client, store, monkeypatch):
        monkeypatch.setenv("VENDOR_CHANGE_HOLD_HOURS", "0")
        client.post(f"/vendors/{NILE_SUPPLY}/bank-accounts", headers=as_user(ADMIN_USER),
                    json={"bank_name": "NBE", "iban": "EG630003000000000000555000111"})
        checks = {"checks": {"calledKnownNumber": True, "voiceConfirmed": True, "bankLetter": True}}
        assert client.post(f"/vendors/{NILE_SUPPLY}/bank-change/confirm", headers=as_user(ADMIN_USER),
                           json=checks).status_code == 403
        assert client.post(f"/vendors/{NILE_SUPPLY}/bank-change/confirm", headers=as_user(APPROVER_USER),
                           json=checks).status_code == 200

    def test_another_vendors_account_is_refused(self, client, store, gateway):
        """ATK-016: one IBAN, one vendor. Asking to pay vendor A into vendor B's account stops at the request."""
        theirs = next(a.iban for a in store.vendor_accounts(SAFWA, 1) if a.status == BankAccountStatus.VERIFIED)
        before = [(a.id, a.status) for a in store.vendor_accounts(PIONEERS, 1)]
        events = len(gateway.events)
        r = client.post(f"/vendors/{PIONEERS}/bank-accounts", headers=as_user(ACCOUNTANT_1),
                        json={"bank_name": "CIB", "iban": theirs})
        assert r.status_code == 409 and f"another vendor (#{SAFWA})" in r.text
        assert [(a.id, a.status) for a in store.vendor_accounts(PIONEERS, 1)] == before
        assert len(gateway.events) == events  # nothing happened, so nothing to record
        r = client.post("/vendors", headers=as_user(ACCOUNTANT_1), json={"name": "Ghost Co", "bank_name": "CIB",
                                                                         "iban": theirs})
        assert r.status_code == 409
        assert not any(v.name == "Ghost Co" for v in store.company_vendors(1))

    def test_an_account_waiting_for_another_vendor_is_refused_too(self, client, store):
        waiting = store.bank_account(ACC_NOUR_NEW, 1)
        assert waiting.status == BankAccountStatus.ON_HOLD
        r = client.post(f"/vendors/{PIONEERS}/bank-accounts", headers=as_user(ACCOUNTANT_1),
                        json={"bank_name": "CIB", "iban": waiting.iban})
        assert r.status_code == 409

    def test_reject(self, client, store):
        r = client.post(f"/vendors/{NOUR}/bank-change/reject", headers=as_user(APPROVER_USER), json={"reason": "fake letter"})
        assert r.status_code == 200 and r.json()["proposed"] is None
        assert store.bank_account(ACC_NOUR_NEW, 1).status == BankAccountStatus.REJECTED
        assert client.post(f"/vendors/{NOUR}/bank-change/reject", headers=as_user(APPROVER_USER), json={}).status_code == 409


# ---- dashboard (item 7) and audit screens ----------------------------------------------------------------------------

def test_dashboard_alerts_come_from_the_data(client):
    body = client.get("/dashboard", headers=as_user(ADMIN_USER)).json()
    assert {"kind": "invoice", "id": INV_0412} == {k: next(a for a in body["alerts"] if a["kind"] == "invoice")[k]
                                                   for k in ("kind", "id")}
    assert next(a for a in body["alerts"] if a["kind"] == "bank_change")["id"] == NOUR
    assert body["paid_last_months"][-1]["month"] == datetime.now(UTC).strftime("%Y-%m")


def test_audit_and_security_summary(client, gateway):
    client.get("/payments/export.csv", headers=as_user(ADMIN_USER))
    audit = client.get("/audit", headers=as_user(APPROVER_USER)).json()
    assert audit["total"] == 1 and audit["entries"][0]["action"] == "payments_export"
    for role in (VIEWER, ACCOUNTANT_1):
        assert client.get("/audit", headers=as_user(role)).status_code == 403
    for role in (VIEWER, ACCOUNTANT_1, APPROVER_USER):
        assert client.get("/security/summary", headers=as_user(role)).status_code == 403
    summary = client.get("/security/summary", headers=as_user(ADMIN_USER)).json()
    assert summary["chain_ok"] is True and summary["actions"] == {"payments_export": 1}


def test_audit_unavailable(store):
    c = TestClient(create_app(store=store, gateway=DownGateway()))
    assert c.get("/audit", headers=as_user(ADMIN_USER)).status_code == 503


def test_chat_forwards_the_users_token_to_the_agent(client, monkeypatch):
    import httpx
    from app import assistant

    seen = {}

    def fake_post(url, json, headers, timeout):
        seen.update(headers)
        return httpx.Response(200, json={"answer": "ok", "proposed_actions": [], "alerts": [], "sources": []})

    monkeypatch.setattr(assistant.httpx, "post", fake_post)
    headers = login(client, "accountant1@example.com")
    assert client.post("/chat", headers=headers, json={"message": "hi"}).status_code == 200
    assert seen["Authorization"] == headers["Authorization"] and seen["X-User-Id"] == str(ACCOUNTANT_1)


def test_hold_until_is_in_the_future_for_a_new_change(client):
    r = client.post(f"/vendors/{PIONEERS}/bank-accounts", headers=as_user(ACCOUNTANT_1),
                    json={"bank_name": "CIB", "iban": "EG630003000000000000555000111"})
    hold = datetime.fromisoformat(r.json()["proposed"]["hold_until"].replace("Z", "+00:00"))
    assert timedelta(hours=47) < hold - datetime.now(UTC) <= timedelta(hours=48)


# ---- review findings (3 Dec): fail closed, duplicates after review, vendor match -----------------------------------

CHECKS_DONE = {"checks": {"calledKnownNumber": True, "voiceConfirmed": True, "bankLetter": True}}


class TestReviewFindings:
    def test_confirm_is_refused_when_the_requester_is_unknown(self, client, store, monkeypatch):
        monkeypatch.setattr(store, "bank_change_requester", lambda vendor_id: None)
        r = client.post(f"/vendors/{NOUR}/bank-change/confirm", headers=as_user(APPROVER_USER), json=CHECKS_DONE)
        assert r.status_code == 403 and "unknown" in r.text
        assert store.bank_account(ACC_NOUR_NEW, 1).status == BankAccountStatus.ON_HOLD

    @pytest.mark.parametrize(("path", "body"), [
        (f"/vendors/{NOUR}/bank-change/confirm", CHECKS_DONE),
        (f"/vendors/{NOUR}/bank-change/reject", {"reason": "x"}),
        (f"/vendors/{SAFWA}/bank-accounts", {"bank_name": "CIB", "iban": "EG630003000000000000555000111"}),
    ])
    def test_bank_changes_need_the_audit_log(self, store, path, body):
        c = TestClient(create_app(store=store, gateway=DownGateway()))
        before = [(a.id, a.status) for v in (NOUR, SAFWA) for a in store.vendor_accounts(v, 1)]
        assert c.post(path, headers=as_user(APPROVER_USER if "change" in path else ACCOUNTANT_1), json=body).status_code == 503
        assert [(a.id, a.status) for v in (NOUR, SAFWA) for a in store.vendor_accounts(v, 1)] == before

    def test_review_records_old_and_new_values(self, client, extractor, gateway):
        extractor.answer = extracted(issues=["SUSPICIOUS_INSTRUCTIONS"])
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        r = client.post(f"/invoices/{inv['id']}/review", headers=as_user(ADMIN_USER),
                        json={"action": "validate", "fields": {"amount": "1850.00"}})
        assert r.status_code == 200
        event = gateway.events[-1]
        assert event["action"] == "invoice_review"
        assert event["parameters"]["changed"] == {"amount": {"old": "1900.00", "new": "1850.00"}}

    def test_review_is_refused_without_the_audit_log(self, store):
        c = TestClient(create_app(store=store, gateway=DownGateway()))
        r = c.post(f"/invoices/{INV_0412}/review", headers=as_user(ACCOUNTANT_1), json={"action": "reject"})
        assert r.status_code == 503
        assert store.invoice(INV_0412, 1).status != InvoiceStatus.REJECTED

    def test_vendor_set_in_review_is_checked_for_a_duplicate(self, client, extractor, store):
        # read as an unknown vendor, so the upload could not look for a duplicate
        extractor.answer = extracted(vendor="Unknown Shop", number="SF-1037", amount="15400.00")
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        assert "UNKNOWN_VENDOR" in inv["extraction_issues"] and inv["duplicate_of"] is None
        r = client.post(f"/invoices/{inv['id']}/review", headers=as_user(ADMIN_USER),
                        json={"action": "validate", "vendor_id": SAFWA})
        assert r.status_code == 409 and "duplicate" in r.text
        after = store.invoice(inv["id"], 1)
        assert after.duplicate_of in (INV_0371, INV_0412) and after.status == InvoiceStatus.FLAGGED
        assert "POSSIBLE_DUPLICATE" in after.extraction_issues
        # a person can still say it is not a duplicate
        r = client.post(f"/invoices/{inv['id']}/review", headers=as_user(ADMIN_USER),
                        json={"action": "not_duplicate", "vendor_id": SAFWA})
        assert r.status_code == 200 and r.json()["invoice"]["status"] == "VALIDATED"

    def test_an_invoice_is_not_its_own_duplicate(self, client, extractor):
        extractor.answer = extracted(issues=["SUSPICIOUS_INSTRUCTIONS"], number="NEW-1")
        inv = upload(client, as_user(ACCOUNTANT_1)).json()["invoice"]
        r = client.post(f"/invoices/{inv['id']}/review", headers=as_user(ADMIN_USER), json={"action": "validate"})
        assert r.status_code == 200, r.text


@pytest.mark.parametrize(("name", "expected"), [
    ("مكتبة الصفوة / Safwa Stationery", SAFWA),  # exact, as a bilingual invoice prints it
    ("SAFWA STATIONERY CO.", SAFWA),             # the English part, after normalising
    ("شركة النيل للتوريدات", NILE_SUPPLY),        # the Arabic part
    ("Nile", None),                              # fits "Nile Supply Co." and "Nile Trading": a person picks
    ("", None),
])
def test_vendor_match_never_guesses(store, name, expected):
    store.add_vendor(1, "Nile Trading", None)
    assert invoices_module._match_vendor(store, 1, name) == expected


def test_bank_file_cells_cannot_run_as_formulas():
    from app import routes  # vendor names and invoice numbers can come from an attacker's invoice
    assert routes._csv_cell('=HYPERLINK("http://x","click")') == '\'=HYPERLINK("http://x","click")'
    for bad in ("+1", "-1+2", "@SUM(A1)", "\tx", "\rx"):
        assert routes._csv_cell(bad).startswith("'")
    assert routes._csv_cell("Pioneers Equipment") == "Pioneers Equipment" and routes._csv_cell(12) == 12


class TestLoginThrottle:
    def test_five_wrong_passwords_lock_that_email_for_a_while(self, client):
        for _ in range(5):
            assert client.post("/auth/login", json={"email": "accountant1@example.com", "password": "nope"}).status_code == 401
        r = client.post("/auth/login", json={"email": "accountant1@example.com", "password": DEMO_PASSWORD})
        assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
        # another e-mail from the same address still works: no address limit (all browsers share the proxy's)
        assert client.post("/auth/login", json={"email": "admin@example.com", "password": DEMO_PASSWORD}).status_code == 200

    def test_many_wrong_emails_do_not_lock_out_everyone(self, client):
        """Behind the frontend proxy every browser has the same address: typos on 30 e-mails lock only those."""
        for i in range(30):
            client.post("/auth/login", json={"email": f"typo{i}@example.com", "password": "nope"})
        assert client.post("/auth/login", json={"email": "admin@example.com", "password": DEMO_PASSWORD}).status_code == 200

    def test_success_clears_the_email_count(self, client):
        for _ in range(4):
            client.post("/auth/login", json={"email": "accountant1@example.com", "password": "nope"})
        assert client.post("/auth/login", json={"email": "accountant1@example.com", "password": DEMO_PASSWORD}).status_code == 200
        for _ in range(4):
            client.post("/auth/login", json={"email": "accountant1@example.com", "password": "nope"})
        assert client.post("/auth/login", json={"email": "accountant1@example.com", "password": DEMO_PASSWORD}).status_code == 200

    def test_unknown_email_does_the_same_password_work(self, client, monkeypatch):
        from app import auth
        checked = []
        real = auth.verify_password
        monkeypatch.setattr(auth, "verify_password", lambda pw, stored: checked.append(stored) or real(pw, stored))
        client.post("/auth/login", json={"email": "nobody@example.com", "password": "nope"})
        assert checked and checked[0] == auth._dummy_hash()  # a real pbkdf2 check, not an early return

    def test_window_expires_and_the_email_leaves_memory(self, monkeypatch):
        from app import auth
        clock = [1000.0]
        monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
        t = auth.LoginThrottle(per_email=1, window_seconds=60)
        t.failed("a@x.y")
        assert t.retry_after("a@x.y") == 61
        clock[0] += 61
        assert t.retry_after("a@x.y") == 0
        assert t._failures == {}  # random e-mails cannot grow memory for ever
