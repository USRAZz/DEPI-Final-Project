"""Tests run the same on a laptop and in CI: the LLM and service settings a developer's .env loaded (ai_core.llm calls
load_dotenv) are removed before every test. A test that needs one sets it itself with monkeypatch."""
import os
import re

import pytest

LLM_SETTINGS = re.compile(
    r"^(LLM_\w+|\w+_API_KEY|\w+_MODEL|\w+_PROVIDER|\w+_ROUTING|JEV_\w+|QUOTA_RETRY_SECONDS|USE_SYSTEM_CERTS|"
    r"EXPLAIN_USE_LLM|BACKEND|AGENT_SERVICE_TOKEN|"
    # service settings from a full .env (Docker host names, tokens, OCR choice) change what the tests talk to
    r"(GATEWAY|AGENT|EXTRACTOR|RISK|API)_URL|AUDIT_VERIFY_TOKEN|GATEWAY_ENABLED|N8N_\w+|OCR_\w+|TESSERACT_CMD)$")


@pytest.fixture(autouse=True)
def no_developer_llm_settings(monkeypatch):
    for name in list(os.environ):
        if LLM_SETTINGS.match(name):
            monkeypatch.delenv(name)
