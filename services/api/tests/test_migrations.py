"""Migration 0001 and row-level security against a real PostgreSQL. Skipped unless TEST_DATABASE_URL is set
(CI sets it with a postgres service). Everything in its public schema is dropped first.

    docker run -d --rm --name sf-pg -e POSTGRES_PASSWORD=test -p 55432:5432 postgres:16
    TEST_DATABASE_URL=postgresql+psycopg://postgres:test@localhost:55432/postgres pytest tests/test_migrations.py
"""
import os
from pathlib import Path

import pytest

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")

API = Path(__file__).resolve().parents[1]
SEED = """
INSERT INTO companies (name, default_language, created_at) VALUES ('A', 'ar', now()), ('B', 'en', now());
INSERT INTO users (company_id, email, full_name, role, language, is_active, created_at) VALUES
    (1, 'maker@a.eg', 'Maker', 'accountant', 'ar', true, now()),
    (1, 'boss@a.eg', 'Boss', 'approver', 'ar', true, now()),
    (2, 'x@b.eg', 'X', 'admin', 'en', true, now());
INSERT INTO vendors (company_id, name, created_at) VALUES (1, 'Nile', now()), (2, 'Delta', now());
INSERT INTO bank_accounts (company_id, vendor_id, bank_name, iban, status, times_paid, created_at)
    VALUES (1, 1, 'NBE', 'EG380019000500000000263180002', 'verified', 0, now());
INSERT INTO invoices (company_id, vendor_id, source, status, file_key, file_sha256, created_at, extraction_issues)
    VALUES (1, 1, 'upload', 'VALIDATED', 'k1', repeat('a', 64), now(), '[]');
INSERT INTO payment_requests (company_id, invoice_id, vendor_id, bank_account_id, creator_id, amount, currency,
                              status, note, created_at)
    VALUES (1, 1, 1, 1, 1, 1500, 'EGP', 'PENDING_APPROVAL', '', now());
"""


def _cfg():
    from alembic.config import Config
    cfg = Config(str(API / "alembic.ini"))
    cfg.set_main_option("script_location", str(API / "migrations"))
    return cfg


@pytest.fixture(scope="module")
def engine():
    from alembic import command
    from sqlalchemy import create_engine, text

    os.environ["DATABASE_URL"] = URL
    eng = create_engine(URL)
    with eng.begin() as c:  # start from an empty schema, whatever an earlier test left behind
        c.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public; GRANT USAGE ON SCHEMA public TO PUBLIC")
    command.upgrade(_cfg(), "head")
    with eng.begin() as c:  # superuser: seeds two tenants (RLS does not apply to superusers)
        c.execute(text(SEED))
    yield eng
    eng.dispose()
    command.downgrade(_cfg(), "base")


def _as(conn, company_id=None, role="securefin_app"):
    from sqlalchemy import text
    conn.execute(text(f"SET LOCAL ROLE {role}"))
    if company_id is not None:
        conn.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)})


APPROVAL = ("INSERT INTO approvals (company_id, payment_request_id, approver_id, approve, hmac_signature, "
            "signed_at, expires_at) VALUES (:c, 1, 2, true, 'sig', now(), now() + interval '72 hours')")
AUDIT = ("INSERT INTO audit_log (timestamp, company_id, action, parameters, source_service, prev_hash, entry_hash) "
         "VALUES (now(), :c, 'authorize', '{}', 'gateway', :p, :e)")


def test_single_head_is_the_latest():
    from alembic.script import ScriptDirectory
    assert ScriptDirectory.from_config(_cfg()).get_heads() == ["0006"]


def test_database_matches_the_orm(engine):
    """app/db.py and the migrated database describe the same tables (a model change needs a migration)."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.db import Base
    with engine.connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []


def test_rows_cannot_point_at_another_companys_rows(engine):
    from sqlalchemy import exc, text
    with pytest.raises(exc.IntegrityError, match="same_company"), engine.begin() as c:  # superuser: only the FK stops it
        c.execute(text("INSERT INTO invoices (company_id, vendor_id, source, status, file_key, file_sha256, created_at, "
                       "extraction_issues) VALUES (1, 2, 'upload', 'VALIDATED', 'k2', repeat('b', 64), now(), '[]')"))


INVOICE = ("INSERT INTO invoices (company_id, vendor_id, source, status, file_key, file_sha256, created_at, "
           "extraction_issues) VALUES (:c, :v, 'upload', 'VALIDATED', :k, :h, now(), '[]')")


def test_same_file_twice_is_refused_per_company(engine):
    from sqlalchemy import exc, text
    with pytest.raises(exc.IntegrityError, match="file_sha256"), engine.begin() as c:
        _as(c, 1)
        c.execute(text(INVOICE), {"c": 1, "v": 1, "k": "k3", "h": "a" * 64})  # same bytes as the seeded invoice
    with engine.begin() as c:  # another company may hold the same file
        _as(c, 2)
        c.execute(text(INVOICE), {"c": 2, "v": 2, "k": "k4", "h": "a" * 64})


def test_line_items_are_numeric_and_follow_their_invoice(engine):
    from sqlalchemy import exc, text
    item = ("INSERT INTO invoice_line_items (company_id, invoice_id, position, description, quantity, unit_price) "
            "VALUES (:c, 1, :p, 'paper', :q, 12.50)")
    with engine.begin() as c:
        _as(c, 1)
        c.execute(text(item), {"c": 1, "p": 1, "q": 3})
    with pytest.raises(exc.IntegrityError, match="quantity"), engine.begin() as c:
        _as(c, 1)
        c.execute(text(item), {"c": 1, "p": 2, "q": 0})
    with pytest.raises(exc.DatabaseError), engine.begin() as c:  # company 2 cannot hang items on company 1's invoice
        _as(c, 2)
        c.execute(text(item), {"c": 2, "p": 3, "q": 1})


def test_ids_are_bigint(engine):
    from sqlalchemy import text
    with engine.begin() as c:
        types = set(c.execute(text("SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
                                   "AND column_name = 'id'")).scalars())
    assert types == {"bigint"}


def test_status_and_role_only_take_contract_values(engine):
    from sqlalchemy import exc, text
    for stmt in ("UPDATE payment_requests SET status = 'PAID'", "UPDATE users SET role = 'root'"):
        with pytest.raises(exc.IntegrityError, match="ck_"), engine.begin() as c:
            c.execute(text(stmt))


def test_no_company_set_returns_zero_rows(engine):
    from sqlalchemy import text
    with engine.begin() as c:
        _as(c)
        assert c.execute(text("SELECT count(*) FROM vendors")).scalar() == 0
        assert c.execute(text("SELECT count(*) FROM companies")).scalar() == 0


def test_each_company_sees_only_its_own_rows(engine):
    from sqlalchemy import text
    with engine.begin() as c:
        _as(c, 1)
        assert c.execute(text("SELECT name FROM vendors")).scalars().all() == ["Nile"]
        assert c.execute(text("SELECT count(*) FROM users")).scalar() == 2
        assert c.execute(text("SELECT count(*) FROM payment_requests")).scalar() == 1
    with engine.begin() as c:
        _as(c, 2)
        assert c.execute(text("SELECT count(*) FROM payment_requests")).scalar() == 0
        assert c.execute(text("SELECT count(*) FROM payment_risk")).scalar() == 0


def test_cannot_write_into_another_company(engine):
    from sqlalchemy import exc, text
    with pytest.raises(exc.ProgrammingError, match="row-level security"), engine.begin() as c:
        _as(c, 1)
        c.execute(text("INSERT INTO vendors (company_id, name, created_at) VALUES (2, 'Evil', now())"))


def test_api_role_can_write_its_own_tables(engine):
    from sqlalchemy import text
    with engine.begin() as c:
        _as(c, 1)
        c.execute(text("INSERT INTO vendors (company_id, name, created_at) VALUES (1, 'Giza', now())"))
        c.execute(text("UPDATE payment_requests SET note = 'checked'"))


def test_api_cannot_forge_an_approval_or_read_the_audit_log(engine):
    from sqlalchemy import exc, text
    with pytest.raises(exc.ProgrammingError, match="permission denied"), engine.begin() as c:
        _as(c, 1)
        c.execute(text(APPROVAL), {"c": 1})
    with pytest.raises(exc.ProgrammingError, match="permission denied"), engine.begin() as c:
        _as(c, 1)
        c.execute(text("SELECT count(*) FROM audit_log"))


def test_gateway_approvals_are_append_only_and_one_per_approver(engine):
    from sqlalchemy import exc, text
    with engine.begin() as c:
        _as(c, 1, role="securefin_gateway")
        c.execute(text(APPROVAL), {"c": 1})
    with pytest.raises(exc.IntegrityError), engine.begin() as c:  # the same person cannot approve twice
        _as(c, 1, role="securefin_gateway")
        c.execute(text(APPROVAL), {"c": 1})
    with pytest.raises(exc.ProgrammingError, match="row-level security"), engine.begin() as c:
        _as(c, 1, role="securefin_gateway")
        c.execute(text(APPROVAL), {"c": 2})
    for stmt in ("UPDATE approvals SET approve = false", "DELETE FROM approvals"):
        with pytest.raises(exc.ProgrammingError, match="permission denied"), engine.begin() as c:
            _as(c, 1, role="securefin_gateway")
            c.execute(text(stmt))
    with engine.begin() as c:
        _as(c, 2, role="securefin_gateway")
        assert c.execute(text("SELECT count(*) FROM approvals")).scalar() == 0


def test_gateway_audit_log_is_append_only_and_per_company(engine):
    from sqlalchemy import exc, text
    with engine.begin() as c:
        _as(c, 1, role="securefin_gateway")
        c.execute(text(AUDIT), {"c": 1, "p": "0" * 64, "e": "1" * 64})
    with pytest.raises(exc.ProgrammingError, match="row-level security"), engine.begin() as c:
        _as(c, 1, role="securefin_gateway")
        c.execute(text(AUDIT), {"c": 2, "p": "1" * 64, "e": "2" * 64})
    with pytest.raises(exc.ProgrammingError, match="permission denied"), engine.begin() as c:
        _as(c, 1, role="securefin_gateway")
        c.execute(text("UPDATE audit_log SET decision = 'ALLOW'"))


def test_even_the_owner_cannot_edit_history(engine):
    from sqlalchemy import exc, text
    for stmt in ("UPDATE audit_log SET decision = 'BLOCK'", "DELETE FROM approvals", "TRUNCATE audit_log"):
        with pytest.raises(exc.DatabaseError, match="append-only"), engine.begin() as c:
            c.execute(text(stmt))


def test_money_columns_are_numeric(engine):
    from sqlalchemy import text
    with engine.begin() as c:
        types = dict(c.execute(text(
            "SELECT table_name || '.' || column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND column_name IN ('amount', 'quantity', 'unit_price')")).all())
    assert types and set(types.values()) == {"numeric"}


# ---- 0003-0006: the later api tables ------------------------------------------------------------------------------

LATER = """
INSERT INTO invoice_files (company_id, file_sha256, content_type, content, created_at)
    VALUES (1, repeat('a', 64), 'application/pdf', '\x25504446', now());
INSERT INTO employee_payees (company_id, user_id, vendor_id) VALUES (1, 1, 1);
INSERT INTO reimbursement_claims (company_id, invoice_id, employee_id, note, created_at) VALUES (1, 1, 1, '', now());
INSERT INTO subscriptions (company_id, plan, status, started_at, current_period_end, updated_by)
    VALUES (1, 'starter', 'active', now(), now() + interval '30 days', 2);
"""
LATER_TABLES = ("invoice_files", "employee_payees", "reimbursement_claims", "subscriptions")


@pytest.fixture(scope="module")
def later(engine):
    from sqlalchemy import text
    with engine.begin() as c:
        c.execute(text(LATER))
    return engine


@pytest.mark.parametrize("table", LATER_TABLES)
def test_later_tables_show_each_company_only_its_rows(later, table):
    from sqlalchemy import text
    for company, expected in ((None, 0), (1, 1), (2, 0)):
        with later.begin() as c:
            _as(c, company)
            assert c.execute(text(f"SELECT count(*) FROM {table}")).scalar() == expected, (table, company)


@pytest.mark.parametrize("table", LATER_TABLES)
def test_later_tables_force_rls_even_for_the_owner(later, table):
    """FORCE: a non-superuser owner login sees nothing without app.company_id (0001's api tables use ENABLE)."""
    from sqlalchemy import text
    with later.begin() as c:
        forced = c.execute(text("SELECT relforcerowsecurity FROM pg_class WHERE relname = :t"), {"t": table}).scalar()
    assert forced is True


def test_api_tables_from_0001_are_enabled_not_forced(engine):
    """Kept on purpose: the owner login looks rows up by id without a company (sign-in, JWT user, gateway lookups)."""
    from sqlalchemy import text
    with engine.begin() as c:
        rows = dict(c.execute(text("SELECT relname, relforcerowsecurity FROM pg_class WHERE relname IN "
                                   "('users', 'vendors', 'invoices', 'payment_requests', 'bank_accounts')")).all())
    assert rows and not any(rows.values())


def test_cannot_insert_a_later_row_for_another_company(later):
    from sqlalchemy import exc, text
    with pytest.raises(exc.ProgrammingError, match="row-level security"), later.begin() as c:
        _as(c, 1)
        c.execute(text("INSERT INTO reimbursement_claims (company_id, invoice_id, employee_id, note, created_at) "
                       "VALUES (2, 1, 3, '', now())"))


def test_subscription_updated_by_must_be_a_user_of_that_company(later):
    from sqlalchemy import exc, text
    with pytest.raises(exc.IntegrityError, match="same_company"), later.begin() as c:
        c.execute(text("UPDATE subscriptions SET updated_by = 3 WHERE company_id = 1"))  # user 3 is company 2's


def test_one_active_payment_request_per_invoice(engine):
    from sqlalchemy import exc, text
    insert = ("INSERT INTO payment_requests (company_id, invoice_id, vendor_id, bank_account_id, creator_id, amount, "
              "currency, status, note, created_at) VALUES (1, 1, 1, 1, 1, 100, 'EGP', :s, '', now())")
    with pytest.raises(exc.IntegrityError, match="one_active_per_invoice"), engine.begin() as c:
        c.execute(text(insert), {"s": "PENDING_APPROVAL"})  # the seed already has a pending one for invoice 1
    with engine.begin() as c:  # a rejected request does not count
        c.execute(text(insert), {"s": "REJECTED"})


def test_one_held_bank_account_per_vendor(engine):
    from sqlalchemy import exc, text
    insert = ("INSERT INTO bank_accounts (company_id, vendor_id, bank_name, iban, status, times_paid, created_at) "
              "VALUES (1, 1, 'CIB', :iban, 'on_hold', 0, now())")
    with engine.begin() as c:
        c.execute(text(insert), {"iban": "EG380019000500000000263180003"})
    with pytest.raises(exc.IntegrityError, match="one_on_hold_per_vendor"), engine.begin() as c:
        c.execute(text(insert), {"iban": "EG380019000500000000263180004"})
