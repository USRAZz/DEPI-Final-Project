from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from .actions import ProposedAction
from .common import ApprovalStatus, Decision, InvoiceStatus, Role
from .vendors import BankAccountStatus


class AuthorizeRequest(BaseModel):
    user_id: int
    role: Role
    company_id: int
    action: ProposedAction
    request_id: str = Field(description="Idempotency / correlation id")


class GatewayDecision(BaseModel):
    decision: Decision
    reasons: list[str] = Field(default_factory=list)
    checks_passed: list[str] = Field(default_factory=list)
    risk_score: float | None = None
    required_approvers: int = 0
    audit_entry_id: int | None = None


class ApprovalRequest(BaseModel):
    payment_request_id: int
    approver_id: int
    approve: bool
    comment: str = Field(default="", max_length=500)
    approver_role: Role | None = Field(default=None, description="Set by the api from the session; gateway BLOCKs if missing")
    company_id: int | None = Field(default=None, description="Set by the api from the session; gateway BLOCKs if missing")


class ApprovalRecord(BaseModel):
    payment_request_id: int
    approver_id: int
    approve: bool
    hmac_signature: str
    signed_at: datetime


class PaymentRequestInfo(BaseModel):
    """Read model served by the api (GET /v1/payment-requests/{id}); the gateway never reads api tables."""

    id: int
    company_id: int
    creator_id: int
    invoice_id: int
    vendor_id: int
    amount: Decimal
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    status: InvoiceStatus
    created_at: datetime
    # The account this payment would be sent to. Optional so an older api still parses, but the gateway
    # refuses to approve or release a payment without a verified account (fail closed).
    bank_account_id: int | None = None
    bank_account_status: BankAccountStatus | None = None
    bank_account_hold_until: datetime | None = None
    # The risk score stored when the request was made (0-100). None = it could not be scored: the gateway then asks
    # for two approvers, like a high score (fail closed).
    risk_score: float | None = Field(default=None, ge=0, le=100)


class ApprovalResult(BaseModel):
    payment_request_id: int
    status: ApprovalStatus
    approvals_received: int = Field(ge=0)
    approvals_required: int = Field(ge=0)
    reasons: list[str] = Field(default_factory=list)
    audit_entry_id: int | None = None


class ExecuteCheckRequest(BaseModel):
    payment_request_id: int
    requested_by: int
    company_id: int


class ExecuteCheckResult(BaseModel):
    allowed: bool
    reasons: list[str] = Field(default_factory=list)
    audit_entry_id: int | None = None


class BankChangeProposal(BaseModel):
    """The api asks: may this user add or replace a vendor's bank account? The IBAN is never sent to the gateway."""

    user_id: int
    role: Role
    company_id: int
    vendor_id: int = Field(gt=0)
    bank_account_id: int = Field(gt=0, description="The new account row, created by the api in status on_hold")
    reason: str = Field(default="", max_length=500)


class BankChangeReview(BaseModel):
    """A second person confirms or rejects a held account. The api fills the account facts from its own database."""

    bank_account_id: int = Field(gt=0)
    vendor_id: int = Field(gt=0)
    company_id: int
    reviewer_id: int
    reviewer_role: Role
    approve: bool
    comment: str = Field(default="", max_length=500)
    requested_by: int = Field(description="Who proposed the account (bank_accounts.requested_by)")
    account_status: BankAccountStatus
    account_hold_until: datetime | None = None


class BankChangeResult(BaseModel):
    """The gateway only decides. The api applies new_status to bank_accounts; the gateway cannot write that table."""

    decision: Decision
    new_status: BankAccountStatus | None = None
    hold_until: datetime | None = None
    reasons: list[str] = Field(default_factory=list)
