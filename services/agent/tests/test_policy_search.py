"""search_policies: BM25 over policies/*.yaml, Arabic questions find the English rules, hits cite their source."""
import pytest
from app import policy_search
from app.tools import search_policies


@pytest.fixture(autouse=True)
def real_policies(monkeypatch):
    monkeypatch.delenv("POLICIES_FILE", raising=False)
    monkeypatch.delenv("POLICIES_DIR", raising=False)


@pytest.mark.parametrize(("question", "expected"), [
    ("كام موافقة محتاجين لو المبلغ فوق 10 آلاف؟", "PAY-001"),
    ("هل اللي عمل الطلب يقدر يوافق عليه؟", "PAY-002"),
    ("تغيير الحساب البنكي للمورد بياخد قد ايه؟", "VEN-001"),
    ("Do payments above 10,000 need two approvers?", "PAY-001"),
    ("Can the creator approve his own payment request?", "PAY-002"),
])
def test_the_rule_that_answers_the_question_is_in_the_top_two_and_cited(question, expected):
    hits = search_policies(question)
    rule = next(h for h in hits[:2] if expected in h["source"])
    assert rule["source"] == f"payments.yaml {expected}"


def test_the_creator_question_also_finds_the_setting():
    hits = search_policies("هل اللي عمل الطلب يقدر يوافق عليه؟")
    assert {h["source"] for h in hits[:2]} == {"defaults.yaml approvals > creator_can_approve", "payments.yaml PAY-002"}


def test_settings_are_found_with_their_section():
    hits = policy_search.search("approval expiry hours")
    assert hits[0]["ref"] == "approvals > approval_expiry_hours" and "72" in hits[0]["text"]


def test_arabic_is_normalized():
    assert policy_search.normalize("الموافقة") == policy_search.normalize("موافقه")
    assert policy_search.normalize("والمبلغ") == "مبلغ"
    assert policy_search.tokens("١٠٠٠٠") == ["10000"]


def test_nothing_matching_says_so(tmp_path, monkeypatch):
    (tmp_path / "p.yaml").write_text("rules:\n  - id: X-1\n    description: lunch break\n", encoding="utf-8")
    monkeypatch.setenv("POLICIES_DIR", str(tmp_path))
    assert search_policies("bank transfer limits") == {"result": "no matching policy found"}
