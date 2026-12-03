# Bank-detail control

Owner: Anan Alaa. Implements threat T03 (bank-detail swap).

## Rule
A new or changed vendor bank account is never paid straight away:
1. **Propose.** An accountant or admin adds or replaces an account. The gateway always answers `PENDING_APPROVAL`: the account is `on_hold` until `now + change_hold_hours` (48). It is never `ALLOW`.
2. **Confirm.** A different person (approver or admin, never the proposer) confirms after the hold ends. Before the hold ends a confirmation is `BLOCK`. A rejection is allowed at any time.
3. **Pay.** A payment can only be approved or released while its account is `verified`.
4. **Audit.** Propose and review each write an audit entry in the company's hash chain, whatever the outcome. The IBAN is never sent to the gateway or written to the log.

All values come from `policies/defaults.yaml` (`bank_details`): `change_hold_hours`, `proposer_roles`, `confirmer_roles`.

## Endpoints
| Endpoint | Caller sends | Gateway answers |
| --- | --- | --- |
| `POST /v1/bank-changes/propose` | `BankChangeProposal` (user, role, company from the session; vendor id; new account id) | `BLOCK`, or `PENDING_APPROVAL` + `new_status=on_hold` + `hold_until` |
| `POST /v1/bank-changes/{id}/review` | `BankChangeReview` (reviewer, `approve`, plus `requested_by`, `account_status`, `account_hold_until` read from the api's database) | `BLOCK` with all reasons, or `ALLOW` + `new_status` (`verified` or `rejected`) |

The gateway only decides. The api owns `bank_accounts` and applies `new_status`; the gateway's database role cannot write that table.

## What changed for payments
`PaymentRequestInfo` now carries `bank_account_id`, `bank_account_status`, `bank_account_hold_until`.
- Approve and execute-check refuse unless the account is `verified` and any hold date has passed. A missing account or status counts as not verified (fail closed). Rejecting a payment still works.
- The approval signature now covers `bank_account_id`. If the account is swapped after approval, execute-check fails with "does not match the current payment details".

## Decision table rows this implements
| Rule | Condition | Outcome |
| --- | --- | --- |
| Bank change cooling | Account proposed, hold not over | HOLD (`on_hold`), confirmation `BLOCK` until `hold_until` |
| Bank change unconfirmed | Account still `on_hold` | Payment approve / execute `BLOCK` |
| Maker-checker on bank change | Reviewer is the proposer | `BLOCK` |
| Role on bank change | Proposer not accountant/admin, or reviewer not approver/admin | `BLOCK` |
| Account swapped | `bank_account_id` differs from the one signed | execute `BLOCK` |

## Assumptions to state in the report
- The gateway trusts the api for the account facts in a review (status, hold end, proposer), as it already trusts the api for role and company. The api is protected by the service token. A later hardening step is for the gateway to re-read the account through an internal api endpoint.
- `/v1/authorize` cannot check the account, because `create_payment_request` has no account parameter. The checks happen at approval and at execute-check.
- Approvals signed before this change no longer verify (the signed data changed). Pre-production they expire in 72 hours anyway.

## Tests
`tests/test_bank_control.py`, `tests/test_bank_endpoints.py`, plus bank-role cases in `tests/test_policy.py`.
