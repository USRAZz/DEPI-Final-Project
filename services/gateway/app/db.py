"""Database access for the gateway's own tables (approvals, audit_log; GitHub issue #15).

Every transaction runs as role securefin_gateway with app.company_id set, so row-level security applies and
the gateway can only SELECT/INSERT these two tables (see services/api/migrations/versions/0001_initial_schema.py). The session
time zone is UTC so timestamps read back exactly as they were signed and hashed.
"""
import os
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text


def normalize_url(url: str) -> str:
    """Neon and Vercel hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the psycopg driver named."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def build_engine() -> Engine | None:
    """None when DATABASE_URL is not set (local runs and unit tests use the in-memory stores)."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        return None
    if os.environ.get("VERCEL"):
        # a warm instance serves many requests: keep a few connections (see services/api/app/db.py serverless_pool)
        return create_engine(normalize_url(url), pool_size=2, max_overflow=4, pool_recycle=240, pool_pre_ping=True,
                             connect_args={"prepare_threshold": None})
    return create_engine(normalize_url(url), pool_pre_ping=True)


@contextmanager
def tenant_tx(engine: Engine, company_id: int):
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL ROLE securefin_gateway"))
        conn.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        conn.execute(text("SELECT set_config('app.company_id', :c, true)"), {"c": str(company_id)})
        yield conn
