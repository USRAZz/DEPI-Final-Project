import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .admin import router as admin_router
from .assistant import router as assistant_router
from .auth import LoginThrottle
from .auth import router as auth_router
from .billing import router as billing_router
from .eta import router as eta_router
from .gateway import Gateway, build_gateway
from .invoices import router as invoices_router
from .ops import router as ops_router
from .reimbursements import router as reimbursements_router
from .risk_features import internal_router
from .routes import router
from .store import DataStore, demo_store
from .vendors import router as vendors_router


def default_store() -> DataStore:
    """PostgreSQL when DATABASE_URL is set (run migrations and `python -m app.seed` first);
    otherwise the in-memory demo data, for local runs without a database."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        return demo_store()
    from .db import make_engine
    from .sql_store import SqlStore

    return SqlStore(make_engine(url))


def create_app(store: DataStore | None = None, gateway: Gateway | None = None) -> FastAPI:
    app = FastAPI(title="SecureFin API", version="0.2.0")
    app.state.store = store or default_store()
    app.state.gateway = gateway or build_gateway()
    app.state.login_throttle = LoginThrottle()
    # The screens call the api through their own origin (/api proxy). CORS only for origins named on purpose.
    origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()]
    if origins:
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"],
                           allow_headers=["Authorization", "Content-Type"], allow_credentials=False)
    app.include_router(auth_router)
    app.include_router(router)
    app.include_router(invoices_router)
    app.include_router(eta_router)
    app.include_router(reimbursements_router)
    app.include_router(billing_router)
    app.include_router(vendors_router)
    app.include_router(admin_router)
    app.include_router(assistant_router)
    app.include_router(internal_router)
    app.include_router(ops_router)
    return app


app = create_app()
