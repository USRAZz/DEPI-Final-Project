"""one active payment request per invoice, one held bank account per vendor; subscriptions.updated_by FK

The api checks both rules in Python before inserting, but two requests at the same moment both pass the check
(check-then-insert race). Partial unique indexes make the database the final judge: the second insert fails and the
api answers 409.
- payment_requests: one row per (company_id, invoice_id) while PENDING_APPROVAL or PAID_SIMULATED
  (a REJECTED request does not block a new one).
- bank_accounts: one on_hold row per (company_id, vendor_id).
- subscriptions.updated_by -> users of the same company (it had no foreign key).

Row-level security, for the record (no change here): 0001's api tables use ENABLE, so the owner login can still look
rows up by id without a company (sign-in by e-mail, the JWT user, gateway lookups by payment request); every
request-time query runs as securefin_app with app.company_id set, which ENABLE filters. Tables whose every access is
company-scoped (invoice_files, employee_payees, reimbursement_claims, subscriptions) use FORCE, which filters the
owner too. tests/test_migrations.py checks both.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-03
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

ACTIVE = "status IN ('PENDING_APPROVAL', 'PAID_SIMULATED')"
HELD = "status = 'on_hold'"


def upgrade() -> None:
    op.create_index("uq_payment_requests_one_active_per_invoice", "payment_requests", ["company_id", "invoice_id"],
                    unique=True, postgresql_where=sa.text(ACTIVE), sqlite_where=sa.text(ACTIVE))
    op.create_index("uq_bank_accounts_one_on_hold_per_vendor", "bank_accounts", ["company_id", "vendor_id"],
                    unique=True, postgresql_where=sa.text(HELD), sqlite_where=sa.text(HELD))
    with op.batch_alter_table("subscriptions") as batch:  # batch: SQLite cannot add a constraint in place
        batch.create_foreign_key("fk_subscriptions_updated_by_same_company", "users",
                                 ["company_id", "updated_by"], ["company_id", "id"])


def downgrade() -> None:
    with op.batch_alter_table("subscriptions") as batch:
        batch.drop_constraint("fk_subscriptions_updated_by_same_company", type_="foreignkey")
    op.drop_index("uq_bank_accounts_one_on_hold_per_vendor", table_name="bank_accounts")
    op.drop_index("uq_payment_requests_one_active_per_invoice", table_name="payment_requests")
