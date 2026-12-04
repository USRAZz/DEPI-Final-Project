# SecureFin AI

Expense and supplier-payment software for small and mid-size companies in Egypt. It reads invoices in Arabic and
English, an assistant answers questions and prepares payments, and every payment passes a security gateway
(permissions, policy, risk, maker-checker, signed approvals) and lands in a tamper-evident audit log.

**The assistant proposes, the gateway decides, the api executes.** No AI component can pay, approve or delete.

## Services

| Folder | What it does | Owner | Port (local) |
|---|---|---|---|
| `services/api` | companies, users, invoices, vendors, payment requests, approvals and execution through the gateway; the screens' backend; forwards chat and reports to the agent | Karim | 8000 |
| `services/agent` | assistant: router, read-only agent loop, alerts with reasons, reports (orchestrator-workers + evaluator), risk explanations | Yousra | 8001 (this machine only) |
| `services/gateway` | allow / hold / block, approvals with HMAC signatures, execute-check, audit hash chain | Anan | 8002 (this machine only) |
| `services/risk` | rule-based risk score with reason codes | Ziad | 8003 |
| `services/extractor` | quarantined invoice reader: OCR → LLM fields → checks (incl. hidden-instruction guard) | Yousra | 8004 |
| `frontend` | React app, Arabic (RTL) and English | Karim + page owners | 5173 |
| `contracts` | the shared data shapes (Pydantic); every service imports them | all four | – |
| `n8n` | eight automations: e-mail intake, decision notifications, nightly audit check, health watch, approval reminders, morning digest, re-read when the reader was down, error alerts (profile `n8n`, `n8n/README.md`) | Ziad | 5678 |
| `ops` | backups with a restore check, health monitoring, production deploy (`ops/README.md`) | Ziad | – |
| `eval` | attack suite (100 cases) and ASR report, OCR benchmark, AI evaluation (`eval/README.md`) | Ziad, Yousra | – |

Flow of one invoice: upload → extractor → api stores it (duplicate and bank-account checks) → a person or the
assistant proposes a payment → gateway decides (role, parameters, risk score from `services/risk`) → approvers sign →
api executes after the gateway's execute-check → audit log.

## Run

```powershell
Copy-Item .env.example .env      # then fill in the keys and change every change-me value
docker compose up -d --build
docker compose exec api alembic upgrade head     # once per new database: the api does not migrate on start
docker compose exec api python -m app.seed       # optional: sample company, users and invoices (empty database only)
python scripts/e2e_smoke.py                      # the whole flow against http://127.0.0.1:8000
```

api docs: http://localhost:8000/docs, screens: http://localhost:5173 (sign in with a sample user's e-mail and
password). The frontend container keeps its Linux `node_modules` in a volume of its own, so your Windows
`frontend/node_modules` is left alone. Every port is published on 127.0.0.1 only, and the `X-User-Id` development login
is off unless you set `DEV_LOGIN=1`. Production uses `ops/deploy/`.

Secrets each service needs: `INTERNAL_SERVICE_TOKEN` (risk and gateway → api), `GATEWAY_SERVICE_TOKEN`
(api → gateway), `AGENT_SERVICE_TOKEN` (api → agent), `APPROVAL_HMAC_KEY` (32+ characters, gateway),
`AUDIT_VERIFY_TOKEN` (n8n → gateway), and an LLM key (`OPENROUTER_API_KEY` with `LLM_PROVIDER=openrouter`).
Without them the services stay closed (503) rather than run unprotected.

## Test

```powershell
make test        # contracts + every service
make test-ai     # the AI part across services (offline, fake LLMs)
make lint
```

CI (`.github/workflows/ci.yml`) runs all of these on every pull request, plus the migrations on PostgreSQL and the
frontend build.

## Run without Docker, test end to end, deploy

```powershell
python -m venv .venv; .venv\Scripts\activate
pip install -e contracts -r services/api/requirements-dev.txt -r services/gateway/requirements-dev.txt `
  -r services/risk/requirements-dev.txt -r services/agent/requirements-dev.txt -r services/extractor/requirements-dev.txt
cd frontend; npm install; cd ..      # once
python scripts/dev_stack.py          # services 8000-8004 + screens on http://localhost:5173, one terminal, Ctrl+C stops all
                                     # (--memory: no database; --no-frontend: services only)
python scripts/e2e_smoke.py          # upload -> gateway -> 2 HMAC approvals -> execute-check -> bank CSV -> audit (30 checks)
```

**Local database.** With `DATABASE_URL` in `.env`, `dev_stack.py` runs the api and the gateway on that PostgreSQL
database, and the data survives restarts; without it (or with `--memory`) every start is fresh sample data. Use a
database of its own, never the site's: on the same Neon server, `CREATE DATABASE securefin_dev`, then
`cd services/api; $env:DATABASE_URL="<its direct URL>"; python -m alembic upgrade head; python -m app.seed`. Also put
fixed `APPROVAL_HMAC_KEY` and `JWT_SECRET` values in `.env` (approvals are signed and stored).

Sample users (sample data only, named after their job): `admin@example.com` (Admin), `approver@example.com`
(Approver), `accountant1@example.com` and `accountant2@example.com` (Accountant 1 and 2), `viewer@example.com`
(Viewer); password `SecureFin@2026`. Sign-in is a JWT (`POST /auth/login`); the `X-User-Id` development login is off
on deployments.

Demo data: the sample company, Sahara Trading Co., works with 21 vendors and all 130 of the team's synthetic
invoices (the four sets in `tests/fixtures/synthetic`). `python -m app.seed` loads all 130, each with its PDF: paid
history from July to November 2026, the newest invoices ready for a payment request (the last 20 arrived by
e-mail), two hard-to-read scans waiting for a person, and the duplicates and bank-detail mismatches flagged for
review (among them two planted in the newest invoices). The PDFs in `services/api/app/demo_invoices/` are the
same invoices with valid fake IBANs, dates moved before 2026-12-04 and, for the varied sets, the same clean /
moderate / hard scan quality (`python data/scripts/generate_demo_invoices.py` renders them again). Upload any of
them to watch the extractor, the vendor match and the duplicate check work on a real file.

**Vercel** (one project: the screens as static files, the five services in one Python function; only the api is
reachable, under `/api`, and the services still talk to each other with their own tokens):

```powershell
cd frontend; npm run build; cd ..
python scripts/build_vercel.py
cd .vercel-build; vercel deploy --prod
python scripts/e2e_smoke.py https://<project>.vercel.app/api
```

Project environment variables: `JWT_SECRET` and `APPROVAL_HMAC_KEY` (required, 32+ random characters),
`DATABASE_URL` (PostgreSQL: the Neon integration on Vercel sets it; run `alembic upgrade head` and `python -m app.seed`
from `services/api` against the *direct* URL once; without it each function instance keeps its own in-memory sample
data; run `python -m app.seed --refresh-dates` when the sample requests pass the gateway's 72 h window),
`OPENROUTER_API_KEY` / `GROQ_API_KEY` (the assistant, reports and the invoice reader; without a key invoices go to a
person as NEEDS-REVIEW with `LLM_UNAVAILABLE`). Scanned PDFs need OCR (PaddleOCR / Tesseract), which runs in Docker,
not on Vercel; text-layer PDFs and images with a vision model work there.

## AI part (Yousra)

- Prompts: `prompts/<name>_v<N>.md`, loaded by `ai_core/prompts.py` (defaults in `DEFAULT_VERSIONS`: extractor v4,
  finance agent v2, report worker and writer v2, the rest v1; `PROMPT_VERSION_<NAME>` pins another). Every outside
  text is wrapped as untrusted data.
- Privacy: IBANs, tax ids, phones and e-mails are masked before any LLM call (`ai_core/privacy.py`).
- Free tiers only: `LLM_FALLBACK_PROVIDERS=openrouter,groq,groq:openai/gpt-oss-120b,groq:qwen/qwen3.8-27b,openai`. When one answers 429
  (free quota used up) the next one answers; it is used again by itself when its quota renews (the reset time the
  provider sends). Check with `python -m ai_core.llm_check` (`--call` for one tiny request each).
- Model choice: one fixed model per role, or `LLM_ROUTING=jev` so OpenRouter's Jev Router picks the model per
  request (`ai_core/llm.py`). Check it with `python -m ai_core.jev_check` (`--call` for one tiny test request).
- Evaluation with the real LLM: `python eval/ai_eval/run_ai_eval.py` (`eval/ai_eval/README.md`). Run it after
  changing a prompt. Attack cases: `eval/attack_suite/`.
- Try it locally: `python -m ai_core.try_ai chat` (or `ask`, `report`, `extract`, `route`, `ocr`).
- On a machine where an antivirus or proxy inspects HTTPS, set `USE_SYSTEM_CERTS=true` (`pip install truststore`).

## Work rules

Branch from `dev` (`feat/<area>/<task>`), small pull requests, the owner of each folder reviews; `contracts/`
changes need all four. No secrets or real data in Git. Pull requests go to `dev`; `dev` is merged into `main` for a
release.
