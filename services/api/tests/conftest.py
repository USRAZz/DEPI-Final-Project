import pytest


@pytest.fixture(autouse=True)
def dev_login_on(monkeypatch):
    """The tests sign in as the sample users with X-User-Id, which is off unless DEV_LOGIN=1 (app/deps.py)."""
    monkeypatch.setenv("DEV_LOGIN", "1")
