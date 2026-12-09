"""The invoice tool speaks the api's status names: a model asking for "READY" must still find VALIDATED invoices."""
import pytest
from app.tools import ToolRegistry


class Spy:
    def __init__(self):
        self.filters = None

    def get_invoices(self, ctx, filters):
        self.filters = filters
        return []


@pytest.mark.parametrize(("asked", "sent"), [("READY", "VALIDATED"), ("ready", "VALIDATED"), ("PAID", "PAID_SIMULATED"),
                                             ("NEEDS_REVIEW", "NEEDS-REVIEW"), ("FLAGGED", "FLAGGED")])
def test_status_words_become_api_statuses(asked, sent):
    spy = Spy()
    ToolRegistry(backend=spy).call("get_invoices", {"status": asked}, ctx=None)
    assert spy.filters["status"] == sent


def test_no_status_stays_no_status():
    spy = Spy()
    ToolRegistry(backend=spy).call("get_invoices", {"vendor_name": "Nile"}, ctx=None)
    assert "status" not in spy.filters


def test_the_prompt_offers_only_real_statuses():
    assert "READY" not in ToolRegistry(backend=Spy()).describe().replace("ready for", "")
