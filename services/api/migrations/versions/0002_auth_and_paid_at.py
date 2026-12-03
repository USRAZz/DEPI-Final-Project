"""users.password_hash (JWT sign-in) and payment_requests.paid_at (the real payment time)

Both columns are nullable: a user without a password cannot sign in (invited users get one), and a payment request
that is not paid has no paid_at. Existing paid rows get paid_at = created_at, the best value known before this.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("password_hash", sa.String(length=255), nullable=True))
    op.add_column("payment_requests", sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE payment_requests SET paid_at = created_at WHERE status = 'PAID_SIMULATED'")


def downgrade() -> None:
    op.drop_column("payment_requests", "paid_at")
    op.drop_column("users", "password_hash")
