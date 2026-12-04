"""Subscriptions: plans, a trial for new companies, limits (402) on users and invoices per month."""
from datetime import UTC, datetime, timedelta

from app.models import Subscription
from app.store import ACCOUNTANT_1, ADMIN_USER, APPROVER_USER
from tests.test_mvp import as_user, client, extractor, gateway, store, upload  # noqa: F401 - fixtures


def set_plan(store, plan, status="active", ends=timedelta(days=30)):  # noqa: F811
    store.set_subscription(Subscription(company_id=1, plan=plan, status=status,
                                        started_at=datetime.now(UTC) - timedelta(days=1),
                                        current_period_end=datetime.now(UTC) + ends))


def test_the_billing_page_shows_plan_usage_and_offers(client):  # noqa: F811
    r = client.get("/billing", headers=as_user(ACCOUNTANT_1)).json()
    assert r["plan"]["key"] == "business" and r["status"] == "active"
    assert r["usage"]["users"] == 5 and r["usage"]["invoices_this_month"] >= 0
    assert [p["key"] for p in r["plans"]] == ["starter", "business", "enterprise"]
    assert r["plans"][0]["price_egp"] == "990" and r["plans"][2]["price_egp"] is None


def test_only_an_admin_changes_the_plan_and_not_below_the_users_in_use(client):  # noqa: F811
    assert client.post("/billing/plan", headers=as_user(ACCOUNTANT_1), json={"plan": "enterprise"}).status_code == 403
    r = client.post("/billing/plan", headers=as_user(ADMIN_USER), json={"plan": "starter"})
    assert r.status_code == 409 and "deactivate" in r.text  # 5 active users, starter allows 3
    r = client.post("/billing/plan", headers=as_user(ADMIN_USER), json={"plan": "enterprise"})
    assert r.status_code == 200 and r.json()["plan"]["key"] == "enterprise" and r.json()["status"] == "active"
    assert client.post("/billing/plan", headers=as_user(ADMIN_USER), json={"plan": "trial"}).status_code == 422


def test_invoices_over_the_monthly_limit_are_refused_with_402(client, store, extractor, monkeypatch):  # noqa: F811
    from app import billing
    set_plan(store, "starter")
    monkeypatch.setitem(billing.PLANS, "starter", billing.PLANS["starter"].model_copy(update={"invoices_per_month": 0}))
    r = upload(client, as_user(ACCOUNTANT_1))
    assert r.status_code == 402 and "monthly" not in r.text and "invoices this month" in r.text
    assert extractor.calls == 0  # refused before the reader runs


def test_inviting_over_the_seat_limit_is_refused(client, store):  # noqa: F811
    set_plan(store, "starter")  # 3 seats, 5 users already active
    r = client.post("/users/invite", headers=as_user(ADMIN_USER),
                    json={"email": "new@example.com", "full_name": "New", "role": "viewer"})
    assert r.status_code == 402 and "active users" in r.text


def test_an_ended_trial_stops_new_invoices_until_a_plan_is_chosen(client, store, extractor):  # noqa: F811
    set_plan(store, "trial", status="trialing", ends=-timedelta(days=1))
    assert client.get("/billing", headers=as_user(APPROVER_USER)).json()["status"] == "expired"
    r = upload(client, as_user(ACCOUNTANT_1))
    assert r.status_code == 402 and "trial has ended" in r.text
    assert client.post("/billing/plan", headers=as_user(ADMIN_USER), json={"plan": "business"}).status_code == 200
    assert upload(client, as_user(ACCOUNTANT_1)).status_code == 201


def test_a_new_company_starts_on_a_trial(client):  # noqa: F811
    r = client.post("/auth/signup", json={"company_name": "Fresh Co", "full_name": "Owner", "email": "o@fresh.co",
                                          "password": "Str0ng!Passw0rd", "language": "en"})
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    b = client.get("/billing", headers={"Authorization": f"Bearer {token}"}).json()
    assert b["plan"]["key"] == "trial" and b["status"] == "trialing" and b["usage"]["users"] == 1
