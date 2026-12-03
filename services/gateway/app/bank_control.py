"""Bank-detail control: a new or changed vendor account is held, confirmed by a second person, and never paid
while unverified. Pure functions: no database, no web framework, no clock (the caller passes `now`).

The gateway only DECIDES. The api owns bank_accounts and applies the returned status (the gateway's database
role cannot touch that table). Anything missing or odd means BLOCK or "not approved" (fail closed).
"""
from datetime import UTC, datetime, timedelta

from securefin_contracts import (
    BankAccountStatus,
    BankChangeProposal,
    BankChangeResult,
    BankChangeReview,
    Decision,
    PaymentRequestInfo,
)

from .policy import GatewayPolicy


def as_utc(value: datetime) -> datetime:
    """A timestamp without a zone is treated as UTC, so comparing it with `now` can never raise."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def propose_change(req: BankChangeProposal, policy: GatewayPolicy, now: datetime) -> BankChangeResult:
    """A proposal is never final: the account always starts on hold, so the answer is never ALLOW."""
    rules = policy.defaults.bank_details
    if req.role not in rules.proposer_roles:
        return BankChangeResult(decision=Decision.BLOCK,
                                reasons=[f"role '{req.role.value}' may not change vendor bank details"])
    hold_until = now + timedelta(hours=rules.change_hold_hours)
    return BankChangeResult(decision=Decision.PENDING_APPROVAL, new_status=BankAccountStatus.ON_HOLD,
                            hold_until=hold_until,
                            reasons=[f"bank account held {rules.change_hold_hours} hours; "
                                     "a second person must confirm it"])


def review_change(req: BankChangeReview, policy: GatewayPolicy, now: datetime) -> BankChangeResult:
    """Confirm (approve=True) or reject (approve=False) a held account. All failing checks are reported."""
    rules = policy.defaults.bank_details
    reasons: list[str] = []
    if req.reviewer_role not in rules.confirmer_roles:
        reasons.append(f"role '{req.reviewer_role.value}' may not confirm bank details")
    if req.reviewer_id == req.requested_by:
        reasons.append("maker-checker: the person who proposed the bank account cannot confirm it")
    if req.account_status != BankAccountStatus.ON_HOLD:
        reasons.append(f"bank account is {req.account_status.value}, not on hold")
    if req.approve:  # a rejection is always safe; only a confirmation has to wait for the hold to end
        if req.account_hold_until is None:
            reasons.append("hold end date unknown: cannot confirm")
        elif as_utc(req.account_hold_until) > now:
            reasons.append(f"hold period is not over until {as_utc(req.account_hold_until).isoformat()}")
    if reasons:
        return BankChangeResult(decision=Decision.BLOCK, reasons=reasons)
    status = BankAccountStatus.VERIFIED if req.approve else BankAccountStatus.REJECTED
    return BankChangeResult(decision=Decision.ALLOW, new_status=status,
                            reasons=["bank account confirmed" if req.approve else "bank account rejected"])


def payment_bank_problems(payment: PaymentRequestInfo, now: datetime) -> list[str]:
    """Why this payment may not go to its bank account right now (empty list = the account is fine)."""
    if payment.bank_account_id is None:
        return ["payment request has no bank account"]
    if payment.bank_account_status is None:
        return ["bank account status unknown"]
    if payment.bank_account_status != BankAccountStatus.VERIFIED:
        return [f"bank account is {payment.bank_account_status.value}: "
                "vendor bank details are not verified, payment blocked"]
    if payment.bank_account_hold_until is not None and as_utc(payment.bank_account_hold_until) > now:
        return ["bank account hold period is not over"]
    return []
