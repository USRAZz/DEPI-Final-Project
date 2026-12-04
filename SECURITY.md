# Security policy

SecureFin moves money, so a security report is the most useful issue anyone can send us.

## Reporting a vulnerability

Use GitHub's **private vulnerability reporting** (Security tab → "Report a vulnerability"). Please do not open a
public issue or pull request for it. Include what you did, what happened, and what you expected; a short
reproduction helps most. We answer within 3 working days and tell you when the fix is out.

Only `main` is supported. The demo data is synthetic: no report needs real invoices, accounts or people.

## In scope

- Paying without the approvals the policy requires (maker-checker, two approvers above the threshold or at high or
  unknown risk), or paying into a bank account that is still on hold
- Reading or changing another company's data (row-level security, tenant headers, tokens)
- Changing or deleting audit entries without the integrity check noticing
- Prompt injection that makes the assistant act beyond the signed-in user's role
- Secrets, bank details or amounts leaking into logs, n8n messages or error answers

## How the code is checked

Every pull request and every Monday (`.github/workflows/security.yml`): known vulnerabilities in the Python and
frontend dependencies (pip-audit, npm audit), leaked secrets in the whole git history (gitleaks), and risky code
patterns (bandit). Dependabot opens update pull requests weekly. The attack suite (`eval/run_asr.py`) runs in CI
and fails on any attack that newly gets through. Design and threat model: `docs/sdd`, `docs/adr`.
