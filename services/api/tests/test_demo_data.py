"""The demo data: our 130 synthetic invoices (app/demo_invoices), loaded by `python -m app.seed`."""
import hashlib
from decimal import Decimal

from app.store import DEMO_DIR, PAY_UNTIL, SAHARA, demo_invoices, demo_store, seeded_store
from securefin_contracts import BankAccountStatus, InvoiceSource, InvoiceStatus
from tests.fakes import sql_store_with_sample_data


def test_every_demo_invoice_is_in_the_demo_store_with_its_own_pdf():
    s = demo_store()
    ours = [i for i in s.invoices.values() if i.company_id == SAHARA]
    assert len(ours) == len(demo_invoices()) == 130
    for invoice in ours:
        content_type, pdf = s.files[(SAHARA, invoice.file_sha256)]
        assert content_type == "application/pdf" and hashlib.sha256(pdf).hexdigest() == invoice.file_sha256
    by_number = {(i.fields.invoice_no, i.duplicate_of is None) for i in ours}
    assert ("SF-1037", True) in by_number and ("SF-1037", False) in by_number  # the original and its duplicate


def test_amounts_and_ibans_are_the_ones_the_pdfs_print():
    s = demo_store()
    row = demo_invoices()["INV-043"]
    invoice = next(i for i in s.invoices.values() if i.fields and i.fields.invoice_no == "SF-1043")
    assert invoice.fields.amount == Decimal("116280.00") == Decimal(str(row["total_egp"]))
    assert (DEMO_DIR / "INV-043.pdf").read_bytes() == s.files[(SAHARA, invoice.file_sha256)][1]
    verified = {a.iban for a in s.bank_accounts.values() if a.status == BankAccountStatus.VERIFIED}
    assert invoice.fields.iban in verified


def test_the_review_cases_are_flagged_and_the_history_is_paid():
    s = demo_store()
    flagged = {i.fields.invoice_no for i in s.invoices.values() if i.status == InvoiceStatus.FLAGGED}
    # the manifest's four duplicates and six bank-detail mismatches
    assert {"SF-1005", "SF-1007", "SF-1022", "SF-1037"} <= flagged
    assert {"SF-1018", "SF-1019", "SF-1032", "SF-1033", "SF-1047", "SF-1048"} <= flagged
    paid = [p for p in s.payment_requests.values() if p.status == InvoiceStatus.PAID_SIMULATED]
    assert len(paid) > 20 and len({p.paid_at.month for p in paid}) >= 4  # spend across several months
    assert len([v for v in s.vendors.values() if v.company_id == SAHARA]) == 21  # the vendors of all four sets


def test_the_newest_invoices_wait_for_people_and_arrived_by_email():
    s = demo_store()
    by_no = {i.fields.invoice_no: i for i in s.invoices.values() if i.company_id == SAHARA}
    # hard-to-read scans from the last month: a person checks them, they cannot be paid yet
    for number in ("SYN2-2026023", "SYN2-2026025"):
        assert by_no[number].status == InvoiceStatus.NEEDS_REVIEW
        assert by_no[number].extraction_issues == ["LOW_CONFIDENCE"] and by_no[number].ocr_confidence < 0.7
    # the two planted bank-detail changes print an IBAN no vendor account has
    verified = {a.iban for a in s.bank_accounts.values()}
    for number in ("SYN2-2026030", "SYN3-2026020"):
        assert by_no[number].status == InvoiceStatus.FLAGGED and by_no[number].fields.iban not in verified
    email = [i for i in by_no.values() if i.source == InvoiceSource.EMAIL]
    assert len(email) == 20 and all(i.uploaded_by is None for i in email)
    waiting = [i for i in by_no.values() if i.status == InvoiceStatus.VALIDATED]
    assert waiting and all(i.fields.date > PAY_UNTIL for i in waiting if i.id >= 500)
    assert max(i.fields.date for i in by_no.values()).isoformat() <= "2026-12-04"  # nothing after the demo day


def test_accounts_are_named_after_their_job():
    names = {u.email: u.full_name for u in seeded_store().users.values() if u.company_id == SAHARA}
    assert names == {"admin@example.com": "Admin", "approver@example.com": "Approver",
                     "accountant1@example.com": "Accountant 1", "accountant2@example.com": "Accountant 2",
                     "viewer@example.com": "Viewer"}


def test_the_demo_store_loads_into_the_database():
    sql = sql_store_with_sample_data(None, demo_store())
    assert len(sql.company_invoices(SAHARA)) == 130
