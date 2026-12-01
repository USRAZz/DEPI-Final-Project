"""invoice_files: the uploaded invoice itself, in the database

On Vercel every function instance has its own temporary disk, so a file saved there was gone for the next request
and the review page showed no image. The bytes now live next to the invoice, one company at a time (row-level
security, like the other api tables). The same file is stored once per company (sha256 key, as invoices).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

TENANT = "NULLIF(current_setting('app.company_id', true), '')::integer"


def upgrade() -> None:
    op.create_table(
        "invoice_files",
        sa.Column("company_id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), sa.ForeignKey("companies.id"),
                  nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("company_id", "file_sha256"),
        sa.CheckConstraint("length(file_sha256) = 64", name="ck_invoice_files_file_sha256"),
    )
    op.execute("GRANT SELECT, INSERT ON invoice_files TO securefin_app")
    op.execute("ALTER TABLE invoice_files ENABLE ROW LEVEL SECURITY;"
               f"CREATE POLICY tenant_isolation ON invoice_files USING (company_id = {TENANT}) "
               f"WITH CHECK (company_id = {TENANT});"
               "ALTER TABLE invoice_files FORCE ROW LEVEL SECURITY;")


def downgrade() -> None:
    op.drop_table("invoice_files")
