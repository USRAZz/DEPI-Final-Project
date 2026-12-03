# services/risk — Risk Engine (explainable rules)

**Owner:** M4 (Ziad) · **Local port:** 8003

**Owns (only this service writes):** the rules engine. `models/` and `notebooks/` are empty placeholders: there is no
trained model yet, so `shap_reasons` is always empty and `model_version` is `rules-demo-v1`.

**Endpoints:** `POST /v1/score` (`RiskRequest` → `RiskScore`), `GET /health`

## Where the features come from
The gateway sends only `invoice_id`. The risk service then calls the api:

`GET {API_URL}/v1/invoices/{id}/risk-features` with header `X-Service-Token: {INTERNAL_SERVICE_TOKEN}` → `RiskFeatures` (from `securefin_contracts`).

- The api computes the facts (booleans and numbers only); raw bank details never leave the api.
- If the call fails (api down, slower than `RISK_FEATURES_TIMEOUT_MS`, 401/404, bad body, token not set), `/v1/score` returns **503**. The gateway treats that as "risk unavailable" and holds the payment. It never falls back to a low score.
- Features sent in the request body (`"features": {...}`) are scored as given and the api is not called. Use this for tests and manual checks.
- The gateway calls `/v1/score` from `/v1/authorize` for every `create_payment_request` (`RISK_URL`).

## Current scoring behavior
The features (fetched from the api, or sent in the request) give points by these rules, and the answer lists the
rule codes that fired:

| Feature | Trigger | Demo points |
| --- | --- | ---: |
| `duplicate_detected: true` | Suspected duplicate invoice | 70 |
| `bank_account_mismatch: true` | Vendor account mismatch | 70 |
| `vendor_change_pending: true` | Vendor bank change awaiting verification | 50 |
| `invoice_total_mismatch: true` | Invoice arithmetic mismatch | 40 |
| `invoice_total_egp: number` | At or above `RISK_AMOUNT_REVIEW_EGP` (default 100,000) | 20 |
| `ocr_confidence: number` | Below 0.65 | 15 |

Points are capped at 100. `RISK_MEDIUM_THRESHOLD` (default 30) and `RISK_HIGH_THRESHOLD` (default 70) determine the returned level. Rule weights and thresholds are provisional demo settings, not approved financial policy. A risk score is advisory: the gateway owns allow/hold/block decisions. Do not send bank account values or other raw sensitive data as rule explanations.

What the score does: at or above `risk.hold_score` (70, `policies/defaults.yaml`) the payment needs **two approvers**
instead of one, and so does a payment the risk service could not score (down or slow: fail closed). The api stores the
score on the payment request and sends it back to the gateway with every approval and execute-check, so the same rule
is counted each time; the approver sees the score and its rule codes. The score is about the invoice (`invoice_id`),
not the payment's own amount; `HIGH_VALUE_REVIEW` only fires for EGP invoices, and any non-EGP payment needs two
approvers anyway (no exchange rate in the policy).

The feature keys are the shared `RiskFeatures` contract (`contracts/securefin_contracts/risk.py`); the api builds them
in `services/api/app/risk_features.py`.

## Run alone
```bash
cd services/risk
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ../../contracts -r requirements-dev.txt
uvicorn app.main:app --reload --port 8003
pytest
```

## Rules
- Import shared types from `securefin_contracts` — never redefine them here.
- Need data owned by another service? Call its endpoint; do not write its tables.
- Document every new endpoint in this README.
