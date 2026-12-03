"""Records only the api stores. Not shared shapes, so they live here and not in contracts/."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from securefin_contracts import PaymentRequestInfo

_INFO_FIELDS = set(PaymentRequestInfo.model_fields)
# Read from other tables when the gateway asks (bank_accounts, payment_risk); never stored on payment_requests.
ACCOUNT_FACTS = {"bank_account_status", "bank_account_hold_until", "risk_score"}


class PaymentRecord(PaymentRequestInfo):
    """A row of the api's payment_requests table: the gateway's PaymentRequestInfo plus what only the api needs."""

    model_config = ConfigDict(extra="forbid")

    bank_account_id: int
    note: str = Field(default="", max_length=500)
    paid_at: datetime | None = None  # set when the simulated payment runs

    def info(self) -> PaymentRequestInfo:
        """What the gateway reads through GET /payments/{id}."""
        return PaymentRequestInfo.model_validate(self.model_dump(include=_INFO_FIELDS))


class Claim(BaseModel):
    """An expense reimbursement: the receipt (an invoice of the company) and the employee to pay back."""

    model_config = ConfigDict(extra="forbid")

    id: int
    company_id: int
    invoice_id: int
    employee_id: int
    note: str = Field(default="", max_length=500)
    created_at: datetime


class Subscription(BaseModel):
    """The company's plan (app/billing.py). No row = a trial from the company's creation."""

    model_config = ConfigDict(extra="forbid")

    company_id: int
    plan: str = Field(pattern=r"^(trial|starter|business|enterprise)$")
    status: str = Field(pattern=r"^(trialing|active|cancelled)$")
    started_at: datetime
    current_period_end: datetime
    updated_by: int | None = None
