"""The n8n workflow files keep the rules in n8n/README.md: n8n notifies, never decides, and messages carry ids,
counts and reason codes only. Checked on the JSON itself, so a change made in the editor and exported back cannot
quietly add an approve button, a money field or an inline secret."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / "n8n" / "workflows").glob("*.json"))
ERROR_WORKFLOW = "sfErrorAlerts0001"
CREDENTIALS = {(c["type"], c["id"]) for c in json.loads((ROOT / "n8n" / "credentials.example.json").read_text())}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_there_are_eight_workflows_with_unique_ids():
    ids = [load(p)["id"] for p in WORKFLOWS]
    assert len(ids) == 8 and len(set(ids)) == 8


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.stem)
def test_every_workflow_is_published_by_the_demo_and_the_setup_steps(path):
    wid = load(path)["id"]
    assert wid in (ROOT / "n8n" / "demo.ps1").read_text(encoding="utf-8")
    assert wid in (ROOT / "n8n" / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("path", [p for p in WORKFLOWS if not p.name.startswith("0-")], ids=lambda p: p.stem)
def test_a_failed_run_raises_an_alert_through_workflow_0(path):
    assert load(path)["settings"]["errorWorkflow"] == ERROR_WORKFLOW


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.stem)
def test_credentials_are_referenced_by_id_only(path):
    for node in load(path)["nodes"]:
        for kind, ref in (node.get("credentials") or {}).items():
            assert set(ref) <= {"id", "name"}, f"{node['name']} carries more than a credential reference"
            assert (kind, ref["id"]) in CREDENTIALS, f"{node['name']}: {kind} {ref['id']} not in credentials.example.json"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.stem)
def test_no_approve_buttons_no_money_fields_no_inline_secrets(path):
    text = path.read_text(encoding="utf-8")
    assert not re.search(r"inline_?keyboard", text, re.I), "approval goes through the app and the gateway only"
    assert not re.search(r"\.(amount|iban|vendor_name)\b", text, re.I), "messages carry ids and codes only"
    assert not re.search(r"[0-9a-f]{40,}|bot\d{6,}:[A-Za-z0-9_-]{30,}", text), "a secret-looking value in the JSON"
    assert '"pinData": {}' in text or '"pinData"' not in text, "pinned test data would be exported with the file"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.stem)
def test_n8n_has_no_database_or_shell_access(path):
    kinds = {node["type"] for node in load(path)["nodes"]}
    banned = {t for t in kinds if re.search(r"postgres|mysql|mongo|redis|executeCommand|ssh", t, re.I)}
    assert not banned, f"n8n goes through the service APIs only: {banned}"
