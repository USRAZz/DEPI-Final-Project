"""subscriptions: the company's plan (Beta; owner Karim). No row = a 30-day trial from the company's creation.

Per company with row-level security, like the other api tables. For Ziad's review (schema owner).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TENANT = "NULLIF(current_setting('app.company_id', true), '')::integer"
Id = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "subscriptions",
        sa.Column("company_id", Id, sa.ForeignKey("companies.id"), primary_key=True),
        sa.Column("plan", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("current_period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", Id, nullable=True),
        sa.CheckConstraint("plan IN ('trial', 'starter', 'business', 'enterprise')", name="ck_subscriptions_plan"),
        sa.CheckConstraint("status IN ('trialing', 'active', 'cancelled')", name="ck_subscriptions_status"),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("GRANT SELECT, INSERT, UPDATE ON subscriptions TO securefin_app")
        op.execute("ALTER TABLE subscriptions ENABLE ROW LEVEL SECURITY;"
                   f"CREATE POLICY tenant_isolation ON subscriptions USING (company_id = {TENANT}) "
                   f"WITH CHECK (company_id = {TENANT});"
                   "ALTER TABLE subscriptions FORCE ROW LEVEL SECURITY;")


def downgrade() -> None:
    op.drop_table("subscriptions")
