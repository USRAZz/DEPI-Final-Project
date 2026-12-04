"""POST /v1/audit/events: the api writes its own actions into the gateway's chain, from a fixed list only."""
import app.main as main
import pytest
from fastapi.testclient import TestClient

client = TestClient(main.app)


@pytest.mark.parametrize("action", sorted(main.API_EVENTS))
def test_every_listed_api_action_is_recorded_in_the_chain(action):
    resp = client.post("/v1/audit/events", json={"company_id": 1, "user_id": None, "action": action,
                                                 "result": "NEEDS_REVIEW", "parameters": {"invoice_id": 7}})
    assert resp.status_code == 200
    entries = client.get("/v1/audit/entries", params={"company_id": 1}).json()
    assert entries["chain_ok"] and entries["entries"][0]["action"] == action
    assert entries["entries"][0]["source_service"] == "api"


def test_the_n8n_reread_is_on_the_list():
    assert "invoice_reread" in main.API_EVENTS


@pytest.mark.parametrize("action", ["execute_payment", "approval", "authorize", "anything_else"])
def test_an_action_off_the_list_is_refused_and_nothing_is_written(action):
    resp = client.post("/v1/audit/events", json={"company_id": 1, "action": action})
    assert resp.status_code == 422
    assert client.get("/v1/audit/entries", params={"company_id": 1}).json()["total"] == 0
