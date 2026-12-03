# Cross-component tests

There are no test files in this folder yet. The end-to-end check of the whole flow is `scripts/e2e_smoke.py`
(upload → gateway → two HMAC approvals → execute-check → bank CSV → audit chain, plus maker-checker, viewer refused,
injected invoice held and replayed upload). Run it against a running stack:

```powershell
docker compose up -d --build        # or: python scripts/dev_stack.py
python scripts/e2e_smoke.py         # default http://127.0.0.1:8000; a deployment: https://<app>/api
```

The cross-service tests that run in CI without a stack are in `tests/` (`python -m pytest -q tests`).
