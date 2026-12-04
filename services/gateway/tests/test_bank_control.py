from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from app.approvals import ApprovalDenied, execute_check, sign_approval, submit_approval
from app.bank_control import payment_bank_problems, propose_change, review_change
from app.policy import load_gateway_policy
from securefin_contracts import (
    ApprovalRecord,
    ApprovalRequest,
    BankAccountStatus,
    BankChangeProposal,
    BankChangeReview,
    Decision,
    ExecuteCheckRequest,
    InvoiceStatus,
    PaymentRequestInfo,
    Role,
)

KEY = b"k" * 32
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
POLICY = load_gateway_policy()


def proposal(role=Role.ACCOUNTANT) -> BankChangeProposal:
    return BankChangeProposal(user_id=7, role=role, company_id=1, vendor_id=3, bank_account_id=5)


def review(**kw) -> BankChangeReview:
    base = {"bank_account_id": 5, "vendor_id": 3, "company_id": 1, "reviewer_id": 10, "reviewer_role": Role.APPROVER,
            "approve": True, "requested_by": 7, "account_status": BankAccountStatus.ON_HOLD,
            "account_hold_until": NOW - timedelta(minutes=1)}
    return BankChangeReview(**{**base, **kw})


def pay(**kw) -> PaymentRequestInfo:
    base = {"id": 1, "company_id": 1, "creator_id": 7, "invoice_id": 2, "vendor_id": 3, "amount": Decimal("500"),
            "currency": "EGP", "status": InvoiceStatus.PENDING_APPROVAL, "created_at": NOW - timedelta(hours=1),
            "bank_account_id": 5, "bank_account_status": BankAccountStatus.VERIFIED, "risk_score": 10}
    return PaymentRequestInfo(**{**base, **kw})


# ---- proposing a new or changed account ---------------------------------------------------

@pytest.mark.parametrize("role", [Role.ACCOUNTANT, Role.ADMIN])
def test_proposal_is_always_held_48_hours_never_allowed(role):
    r = propose_change(proposal(role), POLICY, NOW)
    assert r.decision == Decision.PENDING_APPROVAL
    assert r.new_status == BankAccountStatus.ON_HOLD
    assert r.hold_until == NOW + timedelta(hours=48)


@pytest.mark.parametrize("role", [Role.VIEWER, Role.APPROVER])
def test_proposal_by_other_roles_is_blocked(role):
    r = propose_change(proposal(role), POLICY, NOW)
    assert r.decision == Decision.BLOCK and r.new_status is None and r.hold_until is None


# ---- confirming or rejecting -------------------------------------------------------------

def test_confirm_after_hold_by_a_second_person_is_allowed():
    r = review_change(review(), POLICY, NOW)
    assert r.decision == Decision.ALLOW and r.new_status == BankAccountStatus.VERIFIED


def test_confirm_exactly_when_hold_ends_is_allowed():
    assert review_change(review(account_hold_until=NOW), POLICY, NOW).decision == Decision.ALLOW


def test_confirm_one_second_early_is_blocked():
    r = review_change(review(account_hold_until=NOW + timedelta(seconds=1)), POLICY, NOW)
    assert r.decision == Decision.BLOCK and "not over" in r.reasons[0] and r.new_status is None


def test_proposer_cannot_confirm_even_as_admin():
    r = review_change(review(reviewer_id=7, reviewer_role=Role.ADMIN), POLICY, NOW)
    assert r.decision == Decision.BLOCK and "maker-checker" in r.reasons[0]


@pytest.mark.parametrize("role", [Role.VIEWER, Role.ACCOUNTANT])
def test_roles_that_may_not_confirm_are_blocked(role):
    r = review_change(review(reviewer_role=role), POLICY, NOW)
    assert r.decision == Decision.BLOCK and "may not confirm" in r.reasons[0]


@pytest.mark.parametrize("status", [BankAccountStatus.VERIFIED, BankAccountStatus.REJECTED])
def test_only_a_held_account_can_be_reviewed(status):
    r = review_change(review(account_status=status), POLICY, NOW)
    assert r.decision == Decision.BLOCK and "not on hold" in r.reasons[0]


def test_unknown_hold_end_cannot_be_confirmed():
    r = review_change(review(account_hold_until=None), POLICY, NOW)
    assert r.decision == Decision.BLOCK and "unknown" in r.reasons[0]


def test_hold_date_without_timezone_is_read_as_utc_and_does_not_crash():
    early = (NOW + timedelta(hours=1)).replace(tzinfo=None)
    assert review_change(review(account_hold_until=early), POLICY, NOW).decision == Decision.BLOCK
    late = (NOW - timedelta(hours=1)).replace(tzinfo=None)
    assert review_change(review(account_hold_until=late), POLICY, NOW).decision == Decision.ALLOW


def test_rejecting_is_allowed_before_the_hold_ends():
    r = review_change(review(approve=False, account_hold_until=NOW + timedelta(hours=40)), POLICY, NOW)
    assert r.decision == Decision.ALLOW and r.new_status == BankAccountStatus.REJECTED


def test_rejecting_still_needs_a_second_person_and_a_held_account():
    assert review_change(review(approve=False, reviewer_id=7), POLICY, NOW).decision == Decision.BLOCK
    held = review(approve=False, account_status=BankAccountStatus.VERIFIED)
    assert review_change(held, POLICY, NOW).decision == Decision.BLOCK


def test_all_failing_checks_are_reported_together():
    r = review_change(review(reviewer_id=7, reviewer_role=Role.VIEWER, account_status=BankAccountStatus.REJECTED,
                             account_hold_until=None), POLICY, NOW)
    assert len(r.reasons) == 4


# ---- a payment may only go to a verified account ------------------------------------------

def test_verified_account_has_no_problems():
    assert payment_bank_problems(pay(), NOW) == []


@pytest.mark.parametrize(("kw", "fragment"), [
    ({"bank_account_id": None}, "no bank account"),
    ({"bank_account_status": None}, "unknown"),
    ({"bank_account_status": BankAccountStatus.ON_HOLD}, "not verified"),
    ({"bank_account_status": BankAccountStatus.REJECTED}, "not verified"),
    ({"bank_account_hold_until": NOW + timedelta(minutes=1)}, "hold period"),
])
def test_payment_bank_problems(kw, fragment):
    problems = payment_bank_problems(pay(**kw), NOW)
    assert len(problems) == 1 and fragment in problems[0]


def test_verified_account_with_hold_in_the_past_is_fine():
    assert payment_bank_problems(pay(bank_account_hold_until=NOW - timedelta(hours=1)), NOW) == []


# ---- approvals and execute-check use it ---------------------------------------------------

def approve_req(approver_id=10):
    return ApprovalRequest(payment_request_id=1, approver_id=approver_id, approve=True,
                           approver_role=Role.APPROVER, company_id=1)


def stored(payment, approver_id=10, approve=True, at=NOW):
    return ApprovalRecord(payment_request_id=payment.id, approver_id=approver_id, approve=approve,
                          hmac_signature=sign_approval(KEY, payment, approver_id, approve, at), signed_at=at)


def check(payment, records):
    return execute_check(ExecuteCheckRequest(payment_request_id=1, requested_by=7, company_id=1), payment, records,
                         POLICY, KEY, NOW)


@pytest.mark.parametrize("kw", [{"bank_account_id": None}, {"bank_account_status": BankAccountStatus.ON_HOLD},
                                {"bank_account_status": BankAccountStatus.REJECTED}])
def test_cannot_approve_a_payment_without_a_verified_account(kw):
    with pytest.raises(ApprovalDenied):
        submit_approval(approve_req(), pay(**kw), [], POLICY, KEY, NOW)


def test_rejecting_works_even_when_the_account_is_on_hold():
    payment = pay(bank_account_status=BankAccountStatus.ON_HOLD)
    req = approve_req().model_copy(update={"approve": False})
    result, record = submit_approval(req, payment, [], POLICY, KEY, NOW)
    assert result.status.value == "REJECTED" and record is not None


def test_account_swapped_after_approval_blocks_execution():
    approved = pay(bank_account_id=5)
    records = [stored(approved)]
    assert check(approved, records).allowed is True
    swapped = pay(bank_account_id=99)  # attacker repoints the payment to another (even verified) account
    result = check(swapped, records)
    assert result.allowed is False and any("tampering" in r for r in result.reasons)


def test_account_put_on_hold_after_approval_blocks_execution():
    approved = pay()
    records = [stored(approved)]
    result = check(pay(bank_account_status=BankAccountStatus.ON_HOLD), records)
    assert result.allowed is False and any("not verified" in r for r in result.reasons)


def test_bank_account_is_part_of_the_signature():
    a = sign_approval(KEY, pay(bank_account_id=5), 10, True, NOW)
    assert a != sign_approval(KEY, pay(bank_account_id=6), 10, True, NOW)
    assert a == sign_approval(KEY, pay(bank_account_id=5, bank_account_status=BankAccountStatus.ON_HOLD), 10, True, NOW)


def test_execute_check_without_an_account_is_never_allowed():
    no_account = pay(bank_account_id=None, bank_account_status=None)
    assert check(no_account, [stored(no_account)]).allowed is False
