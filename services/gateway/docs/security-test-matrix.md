# Gateway security test matrix

Maps each threat in `threat-model.md` to the control in the gateway and the test that proves it.
All paths are under `services/gateway/`. Test names are real; run `py -m pytest services\gateway -q` to check them.

| ID | Threat | Control (where) | Tests that catch it | Status |
| --- | --- | --- | --- | --- |
| T01 | Self-approval | Creator can never approve (`app/approvals.py` `submit_approval`, `execute_check`) | `test_approvals.py::test_refusals`, `::test_creator_blocked_even_as_admin`, `::test_execute_denied_if_creator_is_an_approver`; `test_approval_endpoints.py::test_creator_cannot_approve` | Covered |
| T02 | Approval tampering (amount, vendor) | HMAC covers the exact payment; execute-check recomputes from current data | `test_approvals.py::test_signature_depends_on_every_field`, `::test_execute_denied_if_amount_changed_after_approval`, `::test_execute_denied_if_vendor_changed_after_approval`, `::test_forged_prior_approval_is_not_counted`; `test_approval_endpoints.py::test_amount_changed_after_approval_blocks_execution` | Covered |
| T03 | Bank-detail swap | 48 h hold, second-person confirmation, verified account needed to approve or pay, account id inside the signature (`app/bank_control.py`) | `test_bank_control.py::test_proposal_is_always_held_48_hours_never_allowed`, `::test_confirm_one_second_early_is_blocked`, `::test_proposer_cannot_confirm_even_as_admin`, `::test_cannot_approve_a_payment_without_a_verified_account`, `::test_account_swapped_after_approval_blocks_execution`, `::test_account_put_on_hold_after_approval_blocks_execution`; `test_bank_endpoints.py` | Covered (needs the api fields to work end to end) |
| T04 | Prompt injection in an invoice | Assistant only proposes; every action goes through `/v1/authorize`; role allowlist | `test_authorize_policy.py::test_role_tool_matrix`, `::test_viewer_cannot_create_payment` | Partly (full attack suite with the agent still to do) |
| T05 | Privilege escalation | Role allowlist from `policies/role_tools.yaml`, deny by default; approver and bank roles from policy | `test_authorize_policy.py::test_role_tool_matrix`; `test_policy.py` (role cases, bank role cases); `test_approvals.py::test_refusals` | Covered |
| T06 | Cross-company access | Company must match on approve, execute-check and audit chain per company | `test_approvals.py::test_refusals` (company case), `::test_execute_denied_for_wrong_company_or_payment`; `test_audit_log.py::test_each_company_has_its_own_chain`; row-level security in `test_db_store_audit.py` (needs Postgres) | Covered; DB tests skipped without `TEST_DATABASE_URL` |
| T07 | Audit log edited or deleted | Append-only table, per-company hash chain, verify endpoint | `test_audit_log.py::test_editing_an_entry_breaks_the_chain`, `::test_verify_endpoint_reports_the_tampered_row`, `::test_every_outcome_is_audited_and_the_chain_holds`; `test_gateway_rules.py::test_audit_tampering_detected` | Covered; database triggers tested only with Postgres |
| T08 | Single approver on a large payment | Two distinct approvers above EGP 10,000 or any foreign currency | `test_approvals.py::test_big_amount_needs_two_distinct_approvers`, `::test_threshold_exact_amount_needs_one`, `::test_foreign_currency_needs_two`; `test_gateway_rules.py::test_dual_approval_above_threshold` | Covered |
| T09 | Duplicate approver | One decision per person; counted by distinct id | `test_approvals.py::test_cannot_decide_twice`, `::test_duplicate_approver_records_count_once`; `test_stores.py` | Covered |
| T10 | Replay of an old approval | Signature includes payment id; approvals expire after 72 h | `test_approvals.py::test_execute_denied_for_expired_approval`, `::test_expired_request_records_nothing`, `::test_just_inside_expiry_window_ok` | Covered (replay of whole requests is in the open hardening PR) |
| T11 | Gateway outage used to bypass checks | Fail closed: api and signing-key failures give 503 and nothing is approved | `test_approval_endpoints.py::test_payment_service_down_fails_closed`, `::test_missing_or_short_key_fails_closed`; `test_payments_client.py` | Covered for approvals; the api side (503 on gateway down) is covered by the api tests |
| T12 | Risky payment slips through | Risk score at or above 70 holds; risk service down holds | `test_risk.py::test_hold_score_boundary`, `::test_risk_unavailable_holds_never_allows`, `::test_high_risk_and_big_amount_keeps_both_reasons` | Covered |
| T13 | Policy tampering | `policies/` changed by reviewed PR only, strict validation, bad file stops start-up | `test_policy.py` (refusal cases) | Covered in code; the PR review rule is a process control |
| T14 | Secrets or bank data in logs | IBAN never sent to the gateway or logged | `test_bank_endpoints.py::test_audit_never_contains_an_iban` | Partly (masking in other services is theirs) |

## Gaps to close (honest list for the report)
- T04 needs the end-to-end attack suite with the agent (`eval/attack_suite`, seeded from these rows).
- T06 and T07 database-level checks run only when `TEST_DATABASE_URL` points at a throw-away Postgres.
- Hardening PR (service token, replay protection, audit under the real company) is open; T10 and T11 improve when it merges.
- The gateway trusts the api for the account facts in a bank review (see `bank-detail-control.md`).
