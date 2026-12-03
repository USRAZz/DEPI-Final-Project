"""Subscriptions and billing (Beta; owner Karim).

    GET  /billing          the company's plan, usage this month, limits, and the plans on offer
    POST /billing/plan     {plan}   Admin: change the plan (starts a 30-day period)

Plans set two limits: active users, and invoices received per calendar month (uploads, e-mail, ETA imports and
expense receipts all count). Going over a limit returns 402 with a clear reason; nothing already stored is touched.
A company without a subscription row is on a 30-day trial from its creation. No payment provider is connected yet:
choosing a plan records it, and the bill is settled outside the app (bank transfer) until one is.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict

from .deps import AdminDep, StoreDep, UserDep
from .models import Subscription
from .store import DataStore

router = APIRouter(tags=["billing"])
TRIAL_DAYS = 30
PERIOD_DAYS = 30


class Plan(BaseModel):
    key: str
    price_egp: Decimal | None  # None = on request
    users: int | None  # None = no limit
    invoices_per_month: int | None
    assistant: bool = True


PLANS: dict[str, Plan] = {p.key: p for p in [
    Plan(key="trial", price_egp=Decimal(0), users=10, invoices_per_month=200),
    Plan(key="starter", price_egp=Decimal(990), users=3, invoices_per_month=100),
    Plan(key="business", price_egp=Decimal(2990), users=15, invoices_per_month=1000),
    Plan(key="enterprise", price_egp=None, users=None, invoices_per_month=None),
]}
CHOOSABLE = ("starter", "business", "enterprise")


class Usage(BaseModel):
    users: int
    invoices_this_month: int


class BillingView(BaseModel):
    plan: Plan
    status: str  # trialing | active | expired
    period_end: datetime
    usage: Usage
    plans: list[Plan]
    payment_note: str


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: str


def current(store: DataStore, company_id: int) -> Subscription:
    sub = store.subscription(company_id)
    if sub is not None:
        return sub
    company = store.company(company_id)
    started = company.created_at if company else datetime.now(UTC)
    return Subscription(company_id=company_id, plan="trial", status="trialing", started_at=started,
                        current_period_end=started + timedelta(days=TRIAL_DAYS))


def _status(sub: Subscription) -> str:
    end = sub.current_period_end if sub.current_period_end.tzinfo else sub.current_period_end.replace(tzinfo=UTC)
    if sub.plan == "trial" and datetime.now(UTC) > end:
        return "expired"
    return sub.status


def usage(store: DataStore, company_id: int) -> Usage:
    month = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    invoices = sum(1 for i in store.company_invoices(company_id)
                   if (i.created_at if i.created_at.tzinfo else i.created_at.replace(tzinfo=UTC)) >= month)
    users = sum(1 for u in store.company_users(company_id) if u.is_active)
    return Usage(users=users, invoices_this_month=invoices)


def require_room(store: DataStore, company_id: int, what: str, adding: int = 1) -> None:
    """402 when the plan has no room left for `adding` more users or invoices (or the trial ended)."""
    sub = current(store, company_id)
    if _status(sub) == "expired":
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED,
                            ["the free trial has ended: an admin can choose a plan under Plan & billing"])
    plan = PLANS[sub.plan]
    used = usage(store, company_id)
    limit, have = ((plan.users, used.users) if what == "users"
                   else (plan.invoices_per_month, used.invoices_this_month))
    if limit is not None and have + adding > limit:
        thing = "active users" if what == "users" else "invoices this month"
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED,
                            [f"the {plan.key} plan allows {limit} {thing}: an admin can upgrade under Plan & billing"])


@router.get("/billing")
def billing(user: UserDep, store: StoreDep) -> BillingView:
    sub = current(store, user.company_id)
    return BillingView(plan=PLANS[sub.plan], status=_status(sub), period_end=sub.current_period_end,
                       usage=usage(store, user.company_id), plans=[PLANS[k] for k in CHOOSABLE],
                       payment_note="No card is charged in the app yet: SecureFin sends the bill and it is paid by "
                                    "bank transfer.")


@router.post("/billing/plan")
def choose_plan(body: PlanIn, user: AdminDep, store: StoreDep) -> BillingView:
    if body.plan not in CHOOSABLE:
        raise HTTPException(422, [f"choose one of: {', '.join(CHOOSABLE)}"])
    plan = PLANS[body.plan]
    used = usage(store, user.company_id)
    if plan.users is not None and used.users > plan.users:
        raise HTTPException(status.HTTP_409_CONFLICT, [
            f"the {plan.key} plan allows {plan.users} active users and the company has {used.users}: "
            "deactivate some users first"])
    now = datetime.now(UTC).replace(microsecond=0)
    store.set_subscription(Subscription(company_id=user.company_id, plan=plan.key, status="active", started_at=now,
                                        current_period_end=now + timedelta(days=PERIOD_DAYS), updated_by=user.id))
    return billing(user, store)
