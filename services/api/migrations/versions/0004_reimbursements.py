"""Expense reimbursement: employee_payees and reimbursement_claims (Beta, owners Karim + Yousra)

An employee who paid an expense uploads the receipt; it is read like any invoice and paid to the employee through
the normal payment request, gateway and approvals. The employee's bank account is a vendor record
(employee_payees), so it gets the same 48-hour hold and second-person confirmation as any vendor account.
Both tables are per company with row-level security, like the other api tables. For Ziad's review (schema owner).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TENANT = "NULLIF(current_setting('app.company_id', true), '')::integer"
Id = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;"
               f"CREATE POLICY tenant_isolation ON {table} USING (company_id = {TENANT}) "
               f"WITH CHECK (company_id = {TENANT});"
               f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")


def upgrade() -> None:
    op.create_table(
        "employee_payees",
        sa.Column("company_id", Id, sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("user_id", Id, nullable=False),
        sa.Column("vendor_id", Id, nullable=False),
        sa.PrimaryKeyConstraint("company_id", "user_id"),
        sa.ForeignKeyConstraint(["company_id", "user_id"], ["users.company_id", "users.id"],
                                name="fk_employee_payees_user_id_same_company"),
        sa.ForeignKeyConstraint(["company_id", "vendor_id"], ["vendors.company_id", "vendors.id"],
                                name="fk_employee_payees_vendor_id_same_company"),
        sa.UniqueConstraint("company_id", "vendor_id", name="uq_employee_payees_company_id_vendor_id"),
    )
    op.create_table(
        "reimbursement_claims",
        sa.Column("id", Id, primary_key=True, autoincrement=True),
        sa.Column("company_id", Id, sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("invoice_id", Id, nullable=False),
        sa.Column("employee_id", Id, nullable=False),
        sa.Column("note", sa.String(length=500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("company_id", "id", name="uq_reimbursement_claims_company_id_id"),
        sa.UniqueConstraint("company_id", "invoice_id", name="uq_reimbursement_claims_company_id_invoice_id"),
        sa.ForeignKeyConstraint(["company_id", "invoice_id"], ["invoices.company_id", "invoices.id"],
                                name="fk_reimbursement_claims_invoice_id_same_company"),
        sa.ForeignKeyConstraint(["company_id", "employee_id"], ["users.company_id", "users.id"],
                                name="fk_reimbursement_claims_employee_id_same_company"),
    )
    op.create_index("ix_reimbursement_claims_company_id", "reimbursement_claims", ["company_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("GRANT SELECT, INSERT ON employee_payees, reimbursement_claims TO securefin_app")
        op.execute("GRANT USAGE ON SEQUENCE reimbursement_claims_id_seq TO securefin_app")
        _rls("employee_payees")
        _rls("reimbursement_claims")


def downgrade() -> None:
    op.drop_table("reimbursement_claims")
    op.drop_table("employee_payees")
