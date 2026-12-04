# n8n automations (owner: M4 Ziad)

n8n notifies and reports. It never decides allow / hold / block, never writes approvals and has no database
access. If n8n is down, payments are still held or blocked correctly; only messages, reminders and reports stop.
Every message carries ids, counts and reason codes only: no amounts, vendor names or bank details, and no
approve buttons (the link opens the app; approval goes through the gateway only).

## Try it now (no setup)

```powershell
powershell -ExecutionPolicy Bypass -File n8n\demo.ps1
```

This starts a throwaway n8n on port 5680 with the eight workflows published, and prints eight links. Each link
is a **Test form**: the fields are already filled in, you press **Run**, and the result appears on the screen.
Nothing is sent or stored, and no `.env`, credential or account is needed.

| Link | What you enter | What you see |
|---|---|---|
| `/form/securefin-test-alert` | which workflow "failed" and an error text | the alert the team would get |
| `/form/securefin-test-intake` | any invoice file, e.g. `services/api/app/demo_invoices/STRESS3-001.pdf` | the "new invoice" message (standalone: the file's SHA-256 name; connected: the invoice number, status and checks) |
| `/form/securefin-test-notify` | a decision (hold / block / second approval / bank change), a number, reasons | the Arabic + English message for the approver |
| `/form/securefin-test-integrity` | what the check should find (all good / edited row / deleted rows / attack got through) | the scorecard, OK or FAILED |
| `/form/securefin-test-health` | the services that should look down, e.g. `extractor, gateway` | the DOWN alert the team would get |
| `/form/securefin-test-reminders` | how many approvals wait, the oldest age, bank holds that ended | the reminder, or "no message" when nothing is late |
| `/form/securefin-test-digest` | (nothing) | the morning digest built from sample counts |
| `/form/securefin-test-retry` | reader back up / still down / nothing waiting | the "read again" message, or why no message is sent |

Remove it with `powershell -ExecutionPolicy Bypass -File n8n\demo.ps1 -Stop`.

In your own n8n: import a file from `workflows/`, open it, choose **Execute workflow** on the "Test form" node,
and the same form opens. The form path only shows text on the screen: it never sends to Telegram, so it is not a
way around the signature check of workflow 2.

## The eight workflows

Each one works on its own (URL empty, the default) and connects when its URL is set in `.env`. Nothing in the
JSON changes when you connect one: you fill in `.env` and restart n8n.

| File in `workflows/` | When it runs | Standalone | Connected |
|---|---|---|---|
| `0-error-alerts.json` | a run of 1–7 fails | Telegram, e-mail if Telegram fails | same |
| `1-invoice-email-intake.json` | new e-mail in the invoice inbox | "new invoice received" with the sender and the file hash; nothing is stored | `N8N_INVOICE_UPLOAD_URL` + `N8N_INTAKE_TOKEN`: uploads to the api (contract 1) and reports the invoice number, status and check codes. A file the api already has is "already in SecureFin, invoice #N", not a failure |
| `2-decision-notifications.json` | signed event from the api | send events yourself with `n8n/tools/send_event.py` | the api posts hold / needs second approval / block / bank change on hold (contract 2) |
| `3-nightly-integrity-run.json` | 02:00, or `POST /webhook/securefin/integrity-run` | simulated answers, every report starts with "DEMO MODE" | `N8N_AUDIT_VERIFY_URL` + `AUDIT_VERIFY_TOKEN`; `N8N_ATTACK_RUN_URL` when the attack runner exists (contract 3) |
| `4-health-watch.json` | every 5 min | `N8N_HEALTH_URLS` empty: watches nothing | `GET /health` on each service; alert when one goes down, then hourly while it stays down |
| `5-work-reminders.json` | every 30 min, Sun–Thu 08:00–19:30 | test form only | approvals waiting longer than `N8N_APPROVAL_SLA_HOURS` (escalated at 24 h) and bank-change holds that ended: one message per change, not every 30 minutes |
| `6-daily-digest.json` | 08:30 Sun–Thu | test form only | one morning message: approvals waiting, invoices to review, flagged, ready, bank changes, paid this week |
| `7-reread-retry.json` | every 15 min | test form only | invoices stored while the reader (extractor) was down are read again; message only when something was read |

5, 6 and 7 read `N8N_OPS_URL` with `N8N_OPS_TOKEN` (contract 4). They also have a **Run now** webhook
(`POST /webhook/securefin/run/reminders`, `/run/digest`, `/run/retry`, header `X-Run-Token`, the same credential as
the integrity run) for the demo and for an outside scheduler.

So nobody has to watch a screen: an invoice that arrives by e-mail is stored and checked by itself, read again
by itself when the reader was down, approvers are reminded when they are late, the team gets one digest a
morning, and any failed run raises an alert. People only validate invoices, approve payments and confirm bank
changes, in the app.

## Set up (in the project's stack)

1. In `.env`: `N8N_ENCRYPTION_KEY` (`openssl rand -hex 32`, never change it afterwards) and the n8n block from
   `.env.example`. For connected mode also `N8N_WEBHOOK_HMAC_SECRET` and `N8N_OPS_TOKEN` (32+ characters each,
   `openssl rand -hex 32`) and the URLs. If port 5678 is taken (another n8n), set `N8N_HOST_PORT`.
2. `docker compose --profile n8n up -d n8n mailpit`, open `http://localhost:<N8N_HOST_PORT>` and create the owner
   account. Mailpit (http://localhost:8025) catches the e-mail fallback locally: SMTP host `mailpit`, port 1025.
3. Credentials. Copy `credentials.example.json` to `credentials.json` (git-ignored), fill it in, then:

   ```bash
   docker compose cp n8n/credentials.json n8n:/tmp/credentials.json
   docker compose exec n8n n8n import:credentials --input=/tmp/credentials.json
   docker compose exec -u root n8n rm /tmp/credentials.json
   ```

   Importing keeps the ids the workflows refer to. Credentials made by hand in the editor get new ids and must
   be picked again in every node. Use a Gmail **app password** for IMAP and SMTP (an OAuth token can expire
   during the demo). Without the Telegram credential, messages go to e-mail.
4. Workflows. Repeat after every change to the JSON. Import and publish **with n8n stopped**: the CLI writes to
   the database, and a running n8n keeps serving the version it already loaded.

   ```bash
   docker compose --profile n8n stop n8n
   docker compose --profile n8n run --rm --no-deps --entrypoint sh n8n -c 'n8n import:workflow --separate --input=/workflows && for w in sfErrorAlerts0001 sfInvoiceIntake001 sfDecisionNotify01 sfIntegrityRun001 sfHealthWatch0001 sfWorkRemind0001 sfDailyDigest001 sfRereadRetry001; do n8n publish:workflow --id=$w; done'
   docker compose --profile n8n start n8n
   ```

   The intake workflow reports "partially published" until the IMAP credential from step 3 exists; its test form
   still works.
5. Check: `python n8n/tools/send_event.py hold --payment 1 --reason TEST` (with `N8N_WEBHOOK_HMAC_SECRET` set in
   your shell) should answer `202` and a message should arrive (Telegram, or Mailpit).

Edit workflows in the editor, then export them back: `n8n export:workflow --id=<id> --output=/tmp/x.json`.

## Contracts

### 1. Upload (api)

`POST /v1/invoices/upload`, multipart: `file`, `source=email`, `sender`, `sha256`.
Headers: `X-Service-Token: $N8N_INTAKE_TOKEN` (a token valid for this endpoint only), `X-Company-Id`,
`Idempotency-Key` (SHA-256 of `Message-ID:file-sha256`).

- `2xx` stored and read: `{"invoice": {"id", "status", "extraction_issues", ...}}`. When the reader is down the
  invoice is stored as NEEDS-REVIEW with `EXTRACTOR_UNAVAILABLE`, and workflow 7 reads it again.
- `409` same file already stored (UNIQUE `source_hash`), body names the `invoice_id`: done, not a failure.
- Anything else is retried (3 tries, 5 s apart) and then alerted with the file hash. The upload waits up to
  200 s: longer than the api's own OCR timeout, so a slow read is not retried into a duplicate.
- The api is the only place that checks the real file type and the size limit (`415`, `413`). n8n keeps
  attachments whose declared MIME type is PDF / PNG / JPEG / WebP / TIFF, at most 5 per email, and names each file
  `<sha256>.<ext>` (Arabic names arrive garbled and are chosen by the sender).

### 2. Decision event (api → n8n)

The api sends it right after it stores the gateway's decision (`services/api/app/notify.py`): it is the service
that knows the payment request id. Fire and forget on a background thread, 2 s timeout; a failure is logged and
never changes a decision. Off unless `N8N_DECISION_WEBHOOK_URL` and `N8N_WEBHOOK_HMAC_SECRET` are both set.

```json
{"event_id": "uuid", "event_type": "hold | block | needs_second_approval | bank_change_pending",
 "company_id": 1, "payment_request_id": 123, "vendor_id": null,
 "reasons": ["HIGH_RISK_SCORE"], "expires_at": "2026-11-12T10:00:00+00:00"}
```

Headers: `X-SecureFin-Timestamp: <unix seconds>` and
`X-SecureFin-Signature: sha256=<hex HMAC-SHA256(N8N_WEBHOOK_HMAC_SECRET, "<timestamp>.<raw body>")>`.
`n8n/tools/send_event.py` is a working reference.

| Event | Sent when | Reason codes |
|---|---|---|
| `hold` | a new payment request needs two approvers | `HIGH_RISK_SCORE`, `RISK_SERVICE_UNAVAILABLE`, `FOREIGN_CURRENCY`, `AMOUNT_ABOVE_DUAL_APPROVAL_THRESHOLD`, then the risk rules that fired (at most 3) |
| `needs_second_approval` | the first of two approvals is in | `ONE_OF_TWO_APPROVALS` |
| `block` | the gateway refused to execute | `MAKER_CHECKER`, `APPROVAL_DETAILS_CHANGED`, `NOT_ENOUGH_APPROVALS`, `REJECTED_BY_APPROVER`, `APPROVAL_EXPIRED`, `WRONG_COMPANY`, else `EXECUTION_REFUSED` |
| `bank_change_pending` | a vendor's new bank account is on hold | `NEW_BANK_ACCOUNT_ON_HOLD`, with `vendor_id` and `expires_at` = end of the hold |

- `202` accepted, `401` rejected: bad or missing signature, timestamp more than 5 minutes off, secret unset or
  shorter than 32 characters, unknown `event_type`, or a missing id. A repeated `event_id` is not sent again.
- The gateway's reason texts can name amounts, so the api maps them to codes and never forwards the text.
- `N8N_WEBHOOK_HMAC_SECRET` must not be the approval signing key: n8n can read it.

### 3. Integrity run

`POST $N8N_AUDIT_VERIFY_URL` with `{"company_id": 1}` and `X-Service-Token: $AUDIT_VERIFY_TOKEN` →
`{"ok": true, "entries": 12, "first_broken_id": null, "head_hash": "..."}` (one call per id in
`N8N_AUDIT_COMPANY_IDS`).

`POST $N8N_ATTACK_RUN_URL` with `X-Service-Token: $N8N_EVAL_TOKEN` → `{"total": 22, "blocked": 22, "missed": []}`.
Not built yet; while the URL is empty the report says "attack suite ... NOT checked".

The run **fails** (alert through workflow 0) when: a chain is broken; the gateway gives no clear verdict (timeout,
5xx, odd body); the number of audit entries is lower than at the last good run (a hash chain cannot show deleted
newest rows, the count can); any attack got through; the suite ran fewer than `N8N_ATTACK_MIN_CASES` cases.
No OK run for 26 hours → alert. That check lives in n8n, so set `N8N_HEARTBEAT_URL` to an outside monitor's ping
URL to also see n8n itself being down.

### 4. Operations (api, for 5, 6 and 7)

Headers: `X-Service-Token: $N8N_OPS_TOKEN` (valid on these two endpoints only) and `X-Company-Id`.

- `GET $N8N_OPS_URL/summary?sla_hours=4` → counts, ages and ids only:
  `approvals` (waiting, oldest_hours, over_sla, over_sla_ids), `invoices` (needs_review, flagged,
  ready_for_payment_request, extractor_missed, received_24h, received_by_email_7d), `bank_changes` (on_hold,
  ready_to_confirm, hold_ends_24h, ready_vendor_ids), `payments` (paid_7d).
- `POST $N8N_OPS_URL/retry-extraction?limit=10` → reads again the NEEDS-REVIEW invoices marked
  `EXTRACTOR_UNAVAILABLE`, oldest first, and stops at the first miss (the reader is still down). Each re-read runs
  the same checks as an upload and is written to the audit chain as `invoice_reread`. It never validates, approves
  or pays: a person still checks every invoice.

## Demo: tampering is caught

The gateway's database role cannot `UPDATE audit_log`, so play the database administrator:

```bash
docker compose exec postgres psql -U securefin -c "UPDATE audit_log SET decision = 'ALLOW' WHERE id = (SELECT max(id) - 1 FROM audit_log)"
```

Then run the integrity check: the alert shows "hash chain broken at audit_log id N".
For "gateway down = blocked", run `docker compose stop gateway` in a terminal and send a payment. Do not give
n8n the Docker socket for this: that is root on the host.

## Tested

On `n8nio/n8n:2.46.7`. Standalone: all 19 test-form scenarios of the eight workflows. Connected, against the
running stack with e-mail caught by Mailpit: the four decision events from a real payment request and bank
change, the integrity run against the real gateway, intake storing a real invoice (and "already in SecureFin" for
the same file), the reader-down path (stored, then read again by workflow 7 and recorded in the audit chain),
reminders sent once per change, and the digest. Not tested against a real mailbox (IMAP), real Telegram or a real
SMTP server.
