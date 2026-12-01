"""Run the five services on this machine without Docker, wired to each other like docker-compose does.

    python scripts/dev_stack.py            # api 8000, agent 8001, gateway 8002, risk 8003, extractor 8004
    cd frontend && npm run dev             # http://localhost:5173 (proxies /api to :8000)

With DATABASE_URL in .env the api and the gateway use that PostgreSQL database (migrate and seed it first:
cd services/api && python -m alembic upgrade head && python -m app.seed); --memory, or no DATABASE_URL, keeps every
store in memory, so each start begins from the sample data. Service tokens are random per run unless they are set in
.env / the environment (with a database, set APPROVAL_HMAC_KEY so approvals verify across restarts); LLM keys
(OPENROUTER_API_KEY, GROQ_API_KEY, ...) are read from .env.
Ctrl+C stops everything.
"""
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"api": 8000, "agent": 8001, "gateway": 8002, "risk": 8003, "extractor": 8004}


def load_dotenv(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        if value:
            env[key.strip()] = value
    return env


def token(name: str, base: dict[str, str]) -> str:
    value = base.get(name, "")
    return value if value and not value.startswith("change-me") else secrets.token_hex(24)


def main() -> int:
    base = {**load_dotenv(ROOT / ".env"), **{k: v for k, v in os.environ.items() if k.isupper()}}
    shared = {
        "GATEWAY_SERVICE_TOKEN": token("GATEWAY_SERVICE_TOKEN", base),
        "INTERNAL_SERVICE_TOKEN": token("INTERNAL_SERVICE_TOKEN", base),
        "AGENT_SERVICE_TOKEN": token("AGENT_SERVICE_TOKEN", base),
        "AUDIT_VERIFY_TOKEN": token("AUDIT_VERIFY_TOKEN", base),
        "N8N_INTAKE_TOKEN": token("N8N_INTAKE_TOKEN", base),
        "APPROVAL_HMAC_KEY": token("APPROVAL_HMAC_KEY", base),
        "JWT_SECRET": token("JWT_SECRET", base),
    }
    url = {name: f"http://127.0.0.1:{port}" for name, port in PORTS.items()}
    common = {**base, **shared, "PYTHONPATH": str(ROOT), "PYTHONUTF8": "1"}
    from urllib.parse import urlsplit
    db = "" if "--memory" in sys.argv[1:] else common.get("DATABASE_URL", "")
    if db:
        if "APPROVAL_HMAC_KEY" not in base:
            print("DATABASE_URL is set but APPROVAL_HMAC_KEY is not: put a fixed one in .env (approvals are stored)")
            return 2
        parts = urlsplit(db)
        print(f"database   {parts.hostname}{parts.path}")  # never the user name or password
    else:
        common.pop("DATABASE_URL", None)  # in-memory stores: every service on its own sample data
        print("database   none (in-memory sample data)")
    per_service = {
        "api": {"GATEWAY_URL": url["gateway"], "AGENT_URL": url["agent"], "EXTRACTOR_URL": url["extractor"],
                "UPLOAD_DIR": str(ROOT / ".local" / "uploads"), "DEV_LOGIN": base.get("DEV_LOGIN", "0")},
        "agent": {"BACKEND": "api", "API_URL": url["api"]},
        "gateway": {"API_URL": url["api"], "RISK_URL": url["risk"]},
        "risk": {"API_URL": url["api"]},
        "extractor": {},
    }
    procs = []
    for name, port in PORTS.items():
        env = {**common, **per_service[name]}
        cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
               "--app-dir", str(ROOT / "services" / name), "--log-level", "warning"]
        procs.append((name, subprocess.Popen(cmd, env=env, cwd=str(ROOT / "services" / name))))
        print(f"{name:10s} http://127.0.0.1:{port}")
    print("sample users: karim@example.com (admin), mona@example.com (approver), sara@example.com (accountant),"
          " viewer@example.com; password SecureFin@2026")
    try:
        while all(p.poll() is None for _, p in procs):
            time.sleep(1)
        for name, p in procs:
            if p.poll() is not None:
                print(f"{name} stopped with exit code {p.returncode}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for _, p in procs:
            if p.poll() is None:
                p.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
