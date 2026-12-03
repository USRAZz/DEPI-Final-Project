Alembic migrations live ONLY here (owner: M4 Ziad, the database owner). CI fails if there is more than one head.
Other owners: open an issue labelled `schema` or add a migration after rebasing on latest `dev`.

## Run

```bash
docker compose exec api alembic upgrade head      # inside the container (DATABASE_URL from .env)
cd services/api && alembic upgrade head           # locally, with DATABASE_URL set
```

New migration from a change in `app/db.py`: `cd services/api && alembic revision --autogenerate -m "..."`, then read it.

## 0001: the whole schema

`0001` creates every table from `app/db.py` (autogenerate) and the security layer in the same migration:

- Every tenant row carries `company_id`; references are `(company_id, x_id)`, so a row cannot point at another
  company's vendor, user, invoice or account.
- Status, role, language and source columns only accept the shared contract values (CHECK constraints).
- `approvals` and `audit_log` are append-only for everyone (trigger: no UPDATE, DELETE or TRUNCATE).
- Roles `securefin_app` (api) and `securefin_gateway`, and row-level security by `app.company_id`.

`tests/test_migrations.py` fails when `app/db.py` and the migrated database differ.

## 0002-0006

| Revision | Adds | Row-level security | `securefin_app` may |
|---|---|---|---|
| `0002` | `users.password_hash` (JWT sign-in), `payment_requests.paid_at` (existing paid rows get `created_at`) | (columns only) | as 0001 |
| `0003` | `invoice_files`: the uploaded file's bytes, key `(company_id, file_sha256)` | **forced** | SELECT, INSERT |
| `0004` | `employee_payees` (an employee's payout account is a vendor record) and `reimbursement_claims` | **forced** | SELECT, INSERT |
| `0005` | `subscriptions` (plan per company; no row = 30-day trial) | **forced** | SELECT, INSERT, UPDATE |
| `0006` | partial unique indexes: one `PENDING_APPROVAL`/`PAID_SIMULATED` payment request per invoice, one `on_hold` bank account per vendor (two requests at the same moment: the second gets 409); `subscriptions.updated_by` -> a user of the same company | (no change) | as before |

`tests/test_migrations.py` checks that the head is `0006`, that the ORM matches, and, for the four later tables, that
each company sees only its own rows, that RLS is forced, and the 0006 rules.

Notes from the schema review (3 Dec): `invoice_files` has no DELETE grant on purpose (uploaded invoices are financial
evidence and are kept), and `employee_payees` / `reimbursement_claims` are append-only by grant. `invoice_files` is
keyed by `(company_id, file_sha256)` like `invoices.file_sha256`, without a foreign key, because the file is stored
before its invoice row and the sample invoices have no file.

## Row-level security

Each tenant table is filtered by the transaction setting `app.company_id`. Without it, queries return zero rows.
A service switches role in each transaction:

```sql
BEGIN;
SET LOCAL ROLE securefin_gateway;                 -- the api uses securefin_app
SELECT set_config('app.company_id', '42', true);  -- company id from the user's session, never from the request body
-- queries
COMMIT;
```

- `approvals` and `audit_log` belong to the gateway (issue #15). RLS is **forced** on them, `securefin_gateway` may only
  SELECT and INSERT, and `securefin_app` (the api) has no access at all; the api keeps its own copy of each answer in
  `approval_responses`. The gateway sets `expires_at` (72 hours after signing).
- The 0001 api tables have RLS **enabled, not forced**, on purpose: a connection that switches to `securefin_app` sees
  one company, while the owner login can still look a row up by id before the company is known (sign-in by e-mail,
  the JWT user, the gateway's lookups by payment request). Forcing them would need a company on every one of those
  calls. The tables from 0003-0005 are only ever read per company, so they are **forced**: even the owner login must set
  `app.company_id` before it reads or writes them (`_insert_per_company` in `app/sql_store.py` does this for the
  sample data). The api's `SqlStore` runs every read for one company as `securefin_app`; lookups
  that come before the company is known (the signed-in user, service-to-service reads by id) use the owner login.
- `audit_log` columns follow the `AuditEntry` contract plus `company_id`; each company's chain starts with
  `prev_hash = '0' * 64`.

Tests: `tests/test_migrations.py` and `services/gateway/tests/test_db_store_audit.py` (need `TEST_DATABASE_URL`, an empty
PostgreSQL; CI job `migrations-postgres`).
