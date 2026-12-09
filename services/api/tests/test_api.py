import os
from datetime import UTC, datetime, timedelta

import pytest
from app.main import app as default_app
from app.main import create_app
from app.store import (
    ACC_SAFWA,
    ACCOUNTANT_1,
    ACCOUNTANT_2,
    ADMIN_USER,
    APPROVER_USER,
    INV_0412,
    NOUR,
    OUTSIDER,
    PR_187,
    PR_188,
    PR_189,
    PR_190,
    VIEWER,
    seeded_store,
)
from fastapi.testclient import TestClient
from securefin_contracts import ApprovalRequest, ApprovalResult, BankAccountStatus, ExecuteCheckRequest
from tests.fakes import DownGateway, FakeGateway, sql_store_with_sample_data

POSTGRES_URL = os.environ.get("TEST_DATABASE_URL")  # a throwaway PostgreSQL: its tables are dropped


@pytest.fixture(params=["memory", "sqlite", pytest.param("postgres", marks=pytest.mark.skipif(
    not POSTGRES_URL, reason="set TEST_DATABASE_URL to also run on PostgreSQL"))])
def store(request):
    """Every api test runs on each store, so the database one behaves exactly like the in-memory one."""
    if request.param == "memory":
        return seeded_store()
    return sql_store_with_sample_data(POSTGRES_URL if request.param == "postgres" else None)


@pytest.fixture
def gateway(store):
    return FakeGateway(store)


@pytest.fixture
def client(store, gateway):
    return TestClient(create_app(store=store, gateway=gateway))


def as_user(user_id):
    return {"X-User-Id": str(user_id)}


def approve(client, request_id, user_id, approved=True, **extra):
    body = {"approved": approved, **extra}
    return client.post(f"/payment-requests/{request_id}/approvals", json=body, headers=as_user(user_id))


def execute(client, request_id, user_id):
    return client.post(f"/payment-requests/{request_id}/execute", headers=as_user(user_id))


def test_health():
    assert TestClient(default_app).get("/health").json() == {"service": "api", "status": "ok"}


def test_requires_sign_in(client):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers=as_user(9999)).status_code == 401


def test_me(client):
    body = client.get("/me", headers=as_user(ADMIN_USER)).json()
    assert body["full_name"] == "Admin" and body["role"] == "admin"


def test_dashboard_counts_and_money_as_string(client):
    body = client.get("/dashboard", headers=as_user(ADMIN_USER)).json()
    assert body["pending_count"] == 4
    assert body["above_limit_count"] == 1  # only Pioneers' 116,280.00 is above the 10,000 limit
    assert body["flagged_count"] == 1
    assert body["on_hold_count"] == 1
    # computed from the payments paid this month (sample: 6,110.40 + 1,737.36), not a fixed figure
    assert body["month_spend"] == {"amount": "7847.76", "currency": "EGP"}
    assert body["invoices_paid"] == 2
    assert {a["kind"] for a in body["alerts"]} == {"invoice", "bank_change"}
    assert body["pending"][0]["request"]["amount"] == "7047.48"


class TestCompanyIsolation:
    def test_other_company_sees_nothing(self, client):
        headers = as_user(OUTSIDER)
        assert client.get(f"/payment-requests/{PR_187}", headers=headers).status_code == 404
        assert client.get(f"/invoices/{INV_0412}", headers=headers).status_code == 404
        assert client.get(f"/vendors/{NOUR}/bank-change", headers=headers).status_code == 404
        assert client.get("/dashboard", headers=headers).json()["pending_count"] == 0

    def test_other_company_cannot_approve_or_execute(self, client, gateway):
        assert approve(client, PR_187, OUTSIDER).status_code == 404
        assert execute(client, PR_187, OUTSIDER).status_code == 404
        assert gateway.sent == []


class TestApprovals:
    def test_before_any_approval_two_are_expected_above_the_limit(self, client):
        approval = client.get(f"/payment-requests/{PR_187}", headers=as_user(ADMIN_USER)).json()["approval"]
        assert approval == {"status": "PENDING_APPROVAL", "approvals_received": 0, "approvals_required": 2, "reasons": []}

    def test_role_and_company_are_sent_from_the_session(self, client, gateway):
        approve(client, PR_187, APPROVER_USER, comment="checked the invoice")
        assert gateway.sent == [ApprovalRequest(payment_request_id=PR_187, approver_id=APPROVER_USER, approve=True,
                                                comment="checked the invoice", approver_role="approver", company_id=1)]

    def test_client_cannot_send_role_or_company(self, client, gateway):
        assert approve(client, PR_187, APPROVER_USER, approver_role="admin").status_code == 422
        assert approve(client, PR_187, APPROVER_USER, company_id=2).status_code == 422
        assert gateway.sent == []

    def test_creator_is_refused_with_the_gateways_reasons(self, client):
        res = approve(client, PR_190, ADMIN_USER)
        assert res.status_code == 403
        assert res.json()["detail"] == ["maker-checker: the creator cannot approve their own payment request"]

    @pytest.mark.parametrize("user", [ACCOUNTANT_1, VIEWER])
    def test_roles_without_approval_rights_never_reach_the_gateway(self, client, gateway, user):
        assert approve(client, PR_187, user).status_code == 403
        assert gateway.sent == []

    def test_two_approvals_approve_but_wait_for_execution(self, client):
        first = approve(client, PR_187, APPROVER_USER)
        assert first.status_code == 201
        assert first.json()["approval"]["status"] == "PENDING_APPROVAL"

        second = approve(client, PR_187, ADMIN_USER).json()
        assert second["approval"] == {"status": "APPROVED", "approvals_received": 2, "approvals_required": 2, "reasons": []}
        # Stays PENDING_APPROVAL: execute-check only allows a payment in that status.
        assert second["request"]["status"] == "PENDING_APPROVAL"
        assert [a["approver"]["full_name"] for a in second["approvals"]] == ["Approver", "Admin"]

    def test_same_approver_cannot_approve_twice(self, client):
        approve(client, PR_187, APPROVER_USER)
        res = approve(client, PR_187, APPROVER_USER)
        assert res.status_code == 403
        assert res.json()["detail"] == ["this approver has already decided on this payment request"]

    def test_one_rejection_rejects_the_request(self, client):
        body = approve(client, PR_187, APPROVER_USER, approved=False).json()
        assert body["approval"]["status"] == "REJECTED"
        assert body["request"]["status"] == "REJECTED"
        assert approve(client, PR_187, ADMIN_USER).status_code == 409

    def test_expired_answer_is_shown_but_not_listed_as_an_approval(self, client, gateway):
        def expired(req):
            gateway.sent.append(req)
            return ApprovalResult(payment_request_id=req.payment_request_id, status="EXPIRED", approvals_received=0,
                                  approvals_required=1, reasons=["approval window has expired"])

        gateway.submit_approval = expired
        body = approve(client, PR_189, APPROVER_USER).json()
        assert body["approval"]["status"] == "EXPIRED"
        assert body["approval"]["reasons"] == ["approval window has expired"]
        assert body["approvals"] == []

    def test_cannot_approve_payment_to_unverified_account(self, client, store, gateway):
        account_id = store.payment_request_by_id(PR_188).bank_account_id
        store.set_account_status(account_id, BankAccountStatus.REJECTED)  # not verified
        res = approve(client, PR_188, APPROVER_USER)
        assert res.status_code == 409 and "not verified" in res.json()["detail"]
        assert gateway.sent == []


class TestExecution:
    def test_pays_only_after_execute_check_allows(self, client, gateway, store):
        approve(client, PR_187, APPROVER_USER)
        approve(client, PR_187, ADMIN_USER)
        res = execute(client, PR_187, ACCOUNTANT_1)
        assert res.status_code == 200
        assert res.json()["executed"] is True
        assert res.json()["request"]["status"] == "PAID_SIMULATED"
        assert gateway.sent[-1] == ExecuteCheckRequest(payment_request_id=PR_187, requested_by=ACCOUNTANT_1, company_id=1)
        assert store.times_paid(ACC_SAFWA) == 10

    def test_not_enough_approvals_is_refused_and_nothing_is_paid(self, client, store):
        approve(client, PR_187, APPROVER_USER)
        res = execute(client, PR_187, ACCOUNTANT_1)
        assert res.status_code == 409
        assert res.json()["detail"] == ["1 valid approval(s), 2 required"]
        assert store.payment_request_by_id(PR_187).status == "PENDING_APPROVAL"

    def test_cannot_pay_twice(self, client):
        approve(client, PR_189, APPROVER_USER)
        assert execute(client, PR_189, ACCOUNTANT_1).status_code == 200
        res = execute(client, PR_189, ACCOUNTANT_1)
        assert res.status_code == 409 and "PAID_SIMULATED" in res.json()["detail"][0]

    @pytest.mark.parametrize("user", [APPROVER_USER, VIEWER])
    def test_roles_without_execute_rights_are_refused(self, client, user):
        approve(client, PR_189, APPROVER_USER)
        assert execute(client, PR_189, user).status_code == 403

    def test_account_put_on_hold_after_approval_blocks_payment(self, client, store, gateway):
        approve(client, PR_189, APPROVER_USER)
        account_id = store.payment_request_by_id(PR_189).bank_account_id
        store.set_account_status(account_id, BankAccountStatus.ON_HOLD)
        assert execute(client, PR_189, ACCOUNTANT_1).status_code == 409
        assert not any(isinstance(s, ExecuteCheckRequest) for s in gateway.sent)


class TestFailClosed:
    @pytest.fixture
    def gateway(self):
        return DownGateway()

    def test_approval_fails_when_gateway_down(self, client, store):
        res = approve(client, PR_187, APPROVER_USER)
        assert res.status_code == 503 and res.json()["detail"] == ["gateway unavailable: nothing was approved"]
        assert store.payment_request_by_id(PR_187).status == "PENDING_APPROVAL"
        assert store.approvals(PR_187) == []

    def test_payment_fails_when_gateway_down(self, client, store):
        res = execute(client, PR_189, ACCOUNTANT_1)
        assert res.status_code == 503 and res.json()["detail"] == ["gateway unavailable: nothing was paid"]
        assert store.payment_request_by_id(PR_189).status == "PENDING_APPROVAL"


def test_bank_change_view(client):
    body = client.get(f"/vendors/{NOUR}/bank-change", headers=as_user(ADMIN_USER)).json()
    assert body["current"]["status"] == "verified"
    assert body["proposed"]["status"] == "on_hold"
    assert body["proposed"]["times_paid"] == 0
    assert body["requested_by"]["id"] == ACCOUNTANT_2


class TestPaymentInfoForGateway:
    @pytest.fixture(autouse=True)
    def service_token(self, monkeypatch):
        monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "test-service-token")

    def test_returns_payment_request_info(self, client, store):
        res = client.get(f"/payments/{PR_187}", headers={"X-Service-Token": "test-service-token"})
        assert res.status_code == 200
        created_at = store.payment_request_by_id(PR_187).created_at.isoformat().replace("+00:00", "Z")
        assert res.json() == {
            "id": PR_187, "company_id": 1, "creator_id": ACCOUNTANT_1, "invoice_id": INV_0412, "vendor_id": 1,
            "amount": "7047.48", "currency": "EGP", "status": "PENDING_APPROVAL", "created_at": created_at,
            "bank_account_id": 1, "bank_account_status": "verified", "bank_account_hold_until": None,
            "risk_score": 72.0,  # stored when the request was made; the gateway asks two approvers at >= 70
        }

    def test_sample_requests_are_inside_the_gateways_72_hour_window(self):
        now = datetime.now(UTC)
        assert all(now - p.created_at < timedelta(hours=72) for p in seeded_store().payment_requests.values()
                   if p.status.value == "PENDING_APPROVAL")

    def test_unknown_payment_is_404(self, client):
        assert client.get("/payments/9999", headers={"X-Service-Token": "test-service-token"}).status_code == 404

    @pytest.mark.parametrize("headers", [{}, {"X-Service-Token": "wrong"}, as_user(ADMIN_USER)])
    def test_needs_the_service_token(self, client, headers):
        assert client.get(f"/payments/{PR_187}", headers=headers).status_code == 401


class TestDeployment:
    def test_dev_login_is_off_on_vercel_unless_asked_for(self, client, monkeypatch):
        monkeypatch.setenv("VERCEL", "1")
        monkeypatch.delenv("DEV_LOGIN")
        assert client.get("/me", headers=as_user(ADMIN_USER)).status_code == 401
        monkeypatch.setenv("DEV_LOGIN", "1")
        assert client.get("/me", headers=as_user(ADMIN_USER)).status_code == 200

    @pytest.mark.parametrize("key", [None, "short", "change-me-but-long-enough-to-pass-a-length-check"])
    def test_vercel_with_a_database_needs_a_fixed_approval_key(self, monkeypatch, key):
        """A random key per instance would break every stored approval signature after a cold start."""
        import runpy
        from pathlib import Path
        monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host/db")
        if key is None:
            monkeypatch.delenv("APPROVAL_HMAC_KEY", raising=False)
        else:
            monkeypatch.setenv("APPROVAL_HMAC_KEY", key)
        entry = Path(__file__).resolve().parents[3] / "deploy" / "vercel" / "index.py"
        with pytest.raises(RuntimeError, match="APPROVAL_HMAC_KEY"):
            runpy.run_path(str(entry))

    @pytest.mark.parametrize("url", ["postgres://u:p@host/db?sslmode=require", "postgresql://u:p@host/db?sslmode=require",
                                     "postgresql+psycopg://u:p@host/db?sslmode=require"])
    def test_database_urls_get_the_psycopg_driver(self, url):
        from app.db import normalize_url
        assert normalize_url(url) == "postgresql+psycopg://u:p@host/db?sslmode=require"


def test_database_store_keeps_line_items_as_rows():
    """fields.line_items also land in invoice_line_items, numbered in document order."""
    from decimal import Decimal

    from app.db import InvoiceLineItemRow
    from app.store import INV_0412
    from securefin_contracts import LineItem
    from sqlalchemy import select
    from tests.fakes import sql_store_with_sample_data

    sample = seeded_store()
    inv = sample.invoices[INV_0412]
    items = [LineItem(description="A4 paper", quantity=Decimal("10"), unit_price=Decimal("1200.00")),
             LineItem(description="Delivery", quantity=Decimal("1"), unit_price=Decimal("3400.00"))]
    sample.invoices[INV_0412] = inv.model_copy(update={"fields": inv.fields.model_copy(update={"line_items": items})})
    store = sql_store_with_sample_data(POSTGRES_URL, data=sample)
    with store._session() as s:
        rows = s.scalars(select(InvoiceLineItemRow).order_by(InvoiceLineItemRow.position)).all()
    assert [(r.position, r.description, r.quantity, r.unit_price) for r in rows] == [
        (1, "A4 paper", Decimal("10"), Decimal("1200.00")), (2, "Delivery", Decimal("1"), Decimal("3400.00"))]


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes"])
def test_dev_login_is_off_unless_exactly_1(client, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("DEV_LOGIN")
    else:
        monkeypatch.setenv("DEV_LOGIN", value)
    assert client.get("/me", headers=as_user(ADMIN_USER)).status_code == 401
