"""SecureFin on Vercel: the five services in one Python function, the screens as static files.

The browser reaches only services/api, under /api (the same path the Vite dev proxy uses). The other four services
are NOT exposed: their apps run in this process and the services reach each other through an in-process transport
at their usual docker names (http://gateway:8000, ...). Every boundary stays as in docker-compose: the api still sends
X-Service-Token to the gateway, the gateway still signs approvals with HMAC and re-reads the payment from the api,
the agent still calls the api back with the user's own token, the extractor still has no tools.

State: with DATABASE_URL (Neon / any PostgreSQL, after `alembic upgrade head` and `python -m app.seed`) the api and
the gateway keep everything in PostgreSQL. Without it they use the in-memory sample data, which lives as long as the
function instance (a demo mode: a cold start begins from the sample data again).
"""
import importlib
import importlib.util
import os
import secrets
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent / "securefin"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "contracts"))

HOSTS = {"api": "api", "gateway": "gateway", "risk": "risk", "agent": "agent", "extractor": "extractor"}


def _secret(name: str) -> str:
    """Service-to-service tokens: from the project's environment variables, else one random value per instance (the
    services all live in this process, so they agree; nobody outside can know it)."""
    value = os.environ.get(name, "")
    if not value or value.startswith("change-me"):
        value = secrets.token_hex(24)
        os.environ[name] = value
    return value


# Approvals are signed with APPROVAL_HMAC_KEY and the signature is stored. With a database a random key per instance
# would make every stored approval fail its check on the next instance or after a cold start (payments stuck): stop
# here with a clear message instead. Without a database the data dies with the instance anyway, so random is fine.
_hmac = os.environ.get("APPROVAL_HMAC_KEY", "")
if os.environ.get("DATABASE_URL") and (len(_hmac) < 32 or _hmac.startswith("change-me")):
    raise RuntimeError("APPROVAL_HMAC_KEY must be set (32+ characters) in the Vercel project when DATABASE_URL is "
                       "set: stored approval signatures need the same key on every instance")
for _name in ("GATEWAY_SERVICE_TOKEN", "INTERNAL_SERVICE_TOKEN", "AGENT_SERVICE_TOKEN", "AUDIT_VERIFY_TOKEN",
              "APPROVAL_HMAC_KEY", "N8N_INTAKE_TOKEN"):
    _secret(_name)
for _key, _value in {"GATEWAY_URL": "http://gateway:8000", "AGENT_URL": "http://agent:8000",
                     "EXTRACTOR_URL": "http://extractor:8000", "RISK_URL": "http://risk:8000",
                     "API_URL": "http://api:8000", "BACKEND": "api", "PROMPTS_DIR": str(ROOT / "prompts"),
                     "UPLOAD_DIR": "/tmp/securefin-uploads",
                     # No OCR engine fits in a Vercel function: the invoice image is read by a vision model
                     # (test invoices only: the image reaches the provider unmasked).
                     "OCR_ENGINE": "vision", "OCR_VISION_ALLOW_UNMASKED": "true",
                     # inside the function's 300 s (vercel.json): the api waits for the extractor, which keeps a
                     # budget for the LLM steps after the image is read
                     "EXTRACTOR_TIMEOUT_S": "270", "INVOICE_MAX_SECONDS": "240", "LLM_TIMEOUT_SECONDS": "90",
                     "OCR_PROVIDER": "groq" if os.environ.get("GROQ_API_KEY") else "openrouter",
                     # qwen3.8-27b is the Groq model that reads images (llama-4-scout was retired)
                     "OCR_MODEL": "qwen/qwen3.8-27b" if os.environ.get("GROQ_API_KEY") else "google/gemma-4-31b-it:free",
                     "OCR_FALLBACK_PROVIDERS": "openrouter:google/gemma-4-31b-it:free,openrouter:google/gemma-4-26b-a4b-it:free",
                     # text roles: Groq first (measured: 4 s per invoice, all fields right), then OpenRouter's
                     # free router, which can pick a slow "thinking" model (195 s, empty reply) - free tiers only
                     "LLM_PROVIDER": "groq" if os.environ.get("GROQ_API_KEY") else "openrouter",
                     "OPENROUTER_MODEL": "openrouter/free", "GROQ_MODEL": "openai/gpt-oss-20b",
                     "LLM_FALLBACK_PROVIDERS": "groq:openai/gpt-oss-120b,openrouter", "LLM_MAX_TOKENS": "4000",
                     # the assistant calls tools: qwen3.8-27b looks the data up and answers from it;
                     # gpt-oss-20b failed Groq's tool-call parsing and gpt-oss-120b answered without calling a tool
                     "AGENT_PROVIDER": "groq", "AGENT_MODEL": "qwen/qwen3.8-27b",
                     "ROUTER_PROVIDER": "groq", "ROUTER_MODEL": "qwen/qwen3.8-27b"}.items():
    os.environ.setdefault(_key, _value)
os.environ.setdefault("DEV_LOGIN", "0")  # sign-in is JWT only on a public deployment


def _load(name: str):
    """Each service is a package called `app`; here each gets its own name (securefin_<name>)."""
    pkg = f"securefin_{name}"
    root = ROOT / "services" / name / "app"
    spec = importlib.util.spec_from_file_location(pkg, root / "__init__.py", submodule_search_locations=[str(root)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[pkg] = module
    spec.loader.exec_module(module)
    return importlib.import_module(f"{pkg}.main").app


class _InProcess(httpx.BaseTransport):
    """Requests to http://<service>:8000 go to that service's app in this process; anything else (LLM providers)
    goes out over the network as usual."""

    def __init__(self):
        self._network = httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in APPS:
            from starlette.testclient import TestClient

            client = _CLIENTS.get(host)
            if client is None:
                client = _CLIENTS[host] = TestClient(APPS[host], base_url=f"http://{host}:8000",
                                                     raise_server_exceptions=False)
            resp = client.request(request.method, str(request.url.copy_with(scheme="http")),
                                  headers=dict(request.headers), content=request.read())
            return httpx.Response(resp.status_code, headers=resp.headers, content=resp.content, request=request)
        return self._network.handle_request(request)


APPS: dict = {}
_CLIENTS: dict = {}
_original_init = httpx.Client.__init__


def _client_init(self, *args, **kwargs):
    if kwargs.get("transport") is None and not kwargs.get("app"):
        kwargs["transport"] = _InProcess()
    _original_init(self, *args, **kwargs)


httpx.Client.__init__ = _client_init  # the services build httpx.Client / call httpx.post: both come through here

for _service in ("risk", "gateway", "extractor", "agent", "api"):
    APPS[_service] = _load(_service)

from fastapi import FastAPI  # noqa: E402

inner = FastAPI(title="SecureFin", docs_url=None, redoc_url=None, openapi_url=None)
inner.mount("/api", APPS["api"])


@inner.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "services": sorted(APPS), "database": bool(os.environ.get("DATABASE_URL"))}


async def app(scope, receive, send):
    """vercel.json rewrites /api/<rest> to /api/index?__path=<rest>; the function then sees /api/index. Put the
    original path back before routing (and drop the helper parameter from the query string)."""
    if scope["type"] == "http":
        from urllib.parse import parse_qsl, urlencode

        query = parse_qsl(scope.get("query_string", b"").decode(), keep_blank_values=True)
        original = next((v for k, v in query if k == "__path"), None)
        if original is not None:
            path = "/healthz" if original == "__healthz" else "/api/" + original.lstrip("/")
            rest = urlencode([(k, v) for k, v in query if k != "__path"])
            scope = {**scope, "path": path, "raw_path": path.encode(), "root_path": "",
                     "query_string": rest.encode()}
    await inner(scope, receive, send)
