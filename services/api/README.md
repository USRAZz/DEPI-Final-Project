# services/api — Platform & Integration API

**Owner:** M1 (Karim) · **Local port:** 8000

**Owns (only this service writes):** companies, users, vendors, bank_accounts, invoices (and their files),
payment_requests, approval_responses, reimbursement claims, subscriptions, JWT sign-in, the simulated payment executor.
The Alembic migrations live here too (`migrations/`, owner: Ziad).

## Run alone
```bash
cd services/api
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ../../contracts -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
pytest
```

API docs: http://localhost:8000/docs

## Endpoints

The frontend reaches these under `/api`; the dev proxy removes that prefix. Full list with bodies: http://localhost:8000/docs.

| Area | Method and path | Who |
|---|---|---|
| Sign-in (`app/auth.py`) | `POST /auth/login`, `POST /auth/signup` (new company + its Admin; `SIGNUP_ENABLED=0` closes it), `GET /auth/config`, `GET/PATCH /me`, `POST /me/password` | anyone / signed in |
| Dashboard | `GET /dashboard` | signed in |
| Invoices (`app/invoices.py`) | `POST /v1/invoices/upload` (multipart, 10 MB, PDF/images; also n8n with `N8N_INTAKE_TOKEN` + `X-Company-Id`), `GET /invoices/{id}`, `GET /invoices/{id}/view`, `GET /invoices/{id}/file`, `POST /invoices/{id}/review` (`validate`, `not_duplicate`, `reject`) | upload and review: Accountant / Admin |
| ETA e-invoices (`app/eta.py`) | `POST /v1/invoices/import-eta` (Egyptian Tax Authority JSON) | Accountant / Admin |
| Payments (`app/routes.py`) | `POST /payments/propose` (through the gateway's `/v1/authorize`), `GET /payment-requests`, `GET /payment-requests/{id}`, `POST /payment-requests/{id}/approvals`, `POST /payment-requests/{id}/execute`, `GET /payments/export.csv?status=paid\|approved` (bank file) | approve: Approver / Admin; execute and export: Accountant / Admin |
| Vendors (`app/vendors.py`) | `GET /vendors`, `GET /vendors/{id}`, `POST /vendors`, `POST /vendors/{id}/bank-accounts` (new account, on hold), `GET /vendors/{id}/bank-change`, `POST /vendors/{id}/bank-change/confirm`, `POST /vendors/{id}/bank-change/reject` | change: Accountant / Admin; confirm: Approver / Admin, not the requester |
| Expense claims (`app/reimbursements.py`) | `GET/POST /me/reimbursement-account`, `GET/POST /reimbursements` | signed in |
| Billing (`app/billing.py`) | `GET /billing`, `POST /billing/plan` (no row = 30-day trial; uploads answer 402 when the plan's monthly invoices are used up) | change: Admin |
| Admin (`app/admin.py`) | `GET /company`, `GET /users`, `POST /users/invite`, `PATCH /users/{id}`, `GET /audit`, `GET /security/summary` | users: Admin; company, audit and security summary: any signed-in user |
| Assistant (`app/assistant.py`) | `POST /chat`, `POST /reports` (forwarded to the agent), `GET /invoices`, `GET /transactions`, `GET /invoices/{id}/risk` (the agent's read-only tools) | signed in |
| Internal | `GET /payments/{id}` (gateway), `GET /v1/invoices/{id}/risk-features` (risk): both need `X-Service-Token: $INTERNAL_SERVICE_TOKEN` | services |
| Operations for n8n (`app/ops.py`) | `GET /v1/ops/summary` (counts, ages and ids for reminders and the digest), `POST /v1/ops/retry-extraction` (reads again the invoices stored while the extractor was down): `X-Service-Token: $N8N_OPS_TOKEN` + `X-Company-Id` (n8n/README.md, contract 4) | n8n |
| Health | `GET /health` | anyone |

Sign-in: `Authorization: Bearer <JWT>` from `/auth/login`. The `X-User-Id: <id>` development login is off unless
`DEV_LOGIN=1` is set (the tests and the ASR harness set it); anyone who can reach port 8000 can then act as any user,
so use it on this machine only. `/auth/login` allows 5 failed tries per e-mail and 20 per client address in 15 minutes (then 429 with `Retry-After`; in memory, per api process), and an unknown e-mail takes as long as a wrong password.

Execution re-checks the request's status under a lock (`mark_paid`), so two concurrent executes never both pay (the
second gets 409), and a payment request's bank account must be verified **and** belong to the request's vendor.

## Calls to services/gateway

`GATEWAY_URL` (default `http://gateway:8000`), `GATEWAY_TIMEOUT_MS` (default 5000).

- Approve or reject → `POST /v1/approvals/{id}` with `approver_role` and `company_id` from the session.
  The gateway's 403/404/409/422 come back with its reasons; 503, timeouts or an unreadable answer → 503, nothing approved.
- Execute → `POST /v1/execute-check` first; pay only on `allowed: true`, then set `PAID_SIMULATED`.
- After approvals the status stays `PENDING_APPROVAL`: execute-check only allows a payment in that status.

## Events to n8n

`app/notify.py` posts a signed event to `N8N_DECISION_WEBHOOK_URL` after the decision is stored: `hold` (new
request needs two approvers), `needs_second_approval`, `block` (execute refused) and `bank_change_pending`.
Ids and reason codes only, HMAC-SHA256 with `N8N_WEBHOOK_HMAC_SECRET` (32+ characters), a background thread with a
2 s timeout. Off when either is unset; a failure is logged and never changes a decision (n8n/README.md, contract 2).

## Database

With `DATABASE_URL` set the api uses PostgreSQL (`app/sql_store.py`); without it, the in-memory
sample data (`app/store.py`), as before. Both implement `DataStore`, and every api test runs on each.

```bash
export DATABASE_URL=postgresql+psycopg://securefin:change-me@localhost:5432/securefin
alembic upgrade head              # from services/api
python -m app.seed                # demo data (our 130 synthetic invoices, app/demo_invoices), only into an empty database
python -m app.seed --refresh-dates  # sample requests back inside the gateway's 72 h window
```

Migration `0001` creates the api's tables plus `approvals` and `audit_log` (issue #15). Only the
gateway writes those two, and a trigger rejects UPDATE, DELETE and TRUNCATE on them for every user.
`approval_responses` is the api's copy of each answer the gateway gave, for the screens.

Run the api tests on PostgreSQL too (the database's tables are dropped):
`TEST_DATABASE_URL=postgresql+psycopg://... pytest`

## Deploy on Vercel

Vercel installs from `pyproject.toml` + `uv.lock` (entrypoint `app.main:app`, Python 3.12).
`.vercelignore` hides `requirements*.txt`, which stay for Docker and CI. After changing
dependencies, update both lists and run `uv lock` in this folder.

1. **Project:** Vercel → Add New → Project → import `USRAZz/DEPI-Final-Project`.
   Root Directory: `services/api`. Keep **"Include files outside the root directory in the Build Step"**
   on: the contracts at `../../contracts` are installed from there.
2. **Database:** Project → Storage → Create → Neon (Postgres) → connect it to the project.
   It sets `DATABASE_URL`; `postgres://` URLs are accepted (the psycopg driver is added).
3. **Environment variables** (Project → Settings → Environment Variables):

   | Name | Value |
   |---|---|
   | `DATABASE_URL` | Neon's pooled URL (host with `-pooler`), set by step 2 |
   | `INTERNAL_SERVICE_TOKEN` | a long random string, the same one the gateway and risk service use |
   | `JWT_SECRET` | 32+ random characters (without it sign-in answers 503 on Vercel) |
   | `GATEWAY_URL` | the gateway's deployment URL, once it is deployed |
   | `DEV_LOGIN` | `1` only while testing with the sample users; leave unset otherwise |

   Without `DEV_LOGIN=1`, the `X-User-Id` sign-in is off on Vercel: anyone could claim any user.
4. **Schema and sample data**, from your machine against Neon's *direct* (non-pooler) URL:
   ```bash
   export DATABASE_URL="<Neon direct URL>"
   alembic upgrade head
   python -m app.seed
   ```
5. **Check:** `curl https://<project>.vercel.app/health` → `{"service":"api","status":"ok"}`.

On Vercel each request may run on a fresh instance, so nothing is kept in memory between
requests: all state is in Postgres (the gateway stores approvals and the audit log there too).

## Rules the tests hold

Tests run against `tests/fakes.py`, an in-process stand-in that follows the gateway's rules.

- Another company's records are 404, never 403.
- Role and company sent to the gateway come from the session; a body that tries to set them is rejected (422).
- Accountants and viewers cannot approve; approvers and viewers cannot execute. Neither reaches the gateway.
- The gateway's refusal reasons (maker-checker, already decided) reach the caller unchanged.
- A payment runs only when execute-check allows it, and only once.
- Approving or paying needs a verified bank account (not one on hold).
- Gateway down or slow → 503; nothing approved, nothing paid.

## Service rules
- Import shared types from `securefin_contracts` — never redefine them here.
- Need data owned by another service? Call its endpoint; do not write its tables.
- Document every new endpoint in this README.
