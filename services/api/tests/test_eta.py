"""ETA e-invoice import (POST /v1/invoices/import-eta): read as is, checked by code, stored with a drawn PDF."""
import hashlib

from app.store import ACCOUNTANT_1, APPROVER_USER, NILE_SUPPLY, VIEWER
from tests.test_mvp import as_user, client, gateway, store  # noqa: F401 - fixtures

URL = "/v1/invoices/import-eta"


def eta(number="ETA-1001", issuer="Nile Supply Co.", issuer_id="200123456", receiver_id="300987654",
        lines=(("Internet service November", "1", "2017.54", "2300.00"),), tax="282.46", total="2300.00", **extra):
    doc = {
        "issuer": {"type": "B", "id": issuer_id, "name": issuer},
        "receiver": {"type": "B", "id": receiver_id, "name": "Sahara Trading Co."},
        "documentType": "I", "documentTypeVersion": "1.0", "dateTimeIssued": "2026-11-20T10:00:00Z",
        "taxpayerActivityCode": "6110", "internalID": number,
        "invoiceLines": [{"description": d, "itemType": "EGS", "itemCode": "EG-1-1", "unitType": "EA",
                          "quantity": q, "unitValue": {"currencySold": "EGP", "amountEGP": u},
                          "salesTotal": u, "netTotal": u, "total": t,
                          "taxableItems": [{"taxType": "T1", "amount": tax, "subType": "V009", "rate": 14}]}
                         for d, q, u, t in lines],
        "totalSalesAmount": "2017.54", "totalDiscountAmount": "0", "netAmount": "2017.54",
        "taxTotals": [{"taxType": "T1", "amount": tax}], "extraDiscountAmount": "0", "totalAmount": total,
        "signatures": [{"signatureType": "I", "value": "MIIG..."}],
    }
    return {**doc, **extra}


def test_a_valid_e_invoice_is_stored_validated_with_its_pdf(client):  # noqa: F811
    r = client.post(URL, headers=as_user(ACCOUNTANT_1), json=eta(uuid="ABC123", status="Valid"))
    assert r.status_code == 200, r.text
    [result] = r.json()
    assert result["ok"], result
    view = result["invoice"]
    inv = view["invoice"]
    assert inv["source"] == "eta" and inv["status"] == "VALIDATED" and inv["extraction_issues"] == []
    assert inv["vendor_id"] == NILE_SUPPLY and inv["file_key"] == "eta/ABC123.pdf" and inv["ocr_confidence"] == 1.0
    assert inv["fields"]["invoice_no"] == "ETA-1001" and inv["fields"]["amount"] == "2300.00"
    assert inv["fields"]["line_items"][0]["description"] == "Internet service November"
    pdf = client.get(f"/invoices/{inv['id']}/file", headers=as_user(ACCOUNTANT_1))
    assert pdf.content.startswith(b"%PDF-") and hashlib.sha256(pdf.content).hexdigest() == inv["file_sha256"]
    assert b"ETA-1001" in pdf.content and view["has_file"]


def test_lines_that_do_not_add_up_are_flagged(client):  # noqa: F811
    [result] = client.post(URL, headers=as_user(ACCOUNTANT_1), json=eta(total="9999.00")).json()
    assert result["invoice"]["invoice"]["status"] == "FLAGGED"
    assert "TOTAL_MISMATCH" in result["invoice"]["invoice"]["extraction_issues"]


def test_an_invoice_for_another_company_or_not_valid_is_flagged(client, store):  # noqa: F811
    company = store.company(1)
    if hasattr(store, "companies"):
        store.companies[1] = company.model_copy(update={"tax_id": "300987654"})
    else:
        from app.db import CompanyRow
        with store._session.begin() as s:
            s.get(CompanyRow, 1).tax_id = "300987654"
    [ok] = client.post(URL, headers=as_user(ACCOUNTANT_1), json=eta(number="A-1")).json()
    assert ok["invoice"]["invoice"]["status"] == "VALIDATED"
    [other] = client.post(URL, headers=as_user(ACCOUNTANT_1), json=eta(number="A-2", receiver_id="111")).json()
    assert "ETA_NOT_ADDRESSED_TO_COMPANY" in other["invoice"]["invoice"]["extraction_issues"]
    [cancelled] = client.post(URL, headers=as_user(ACCOUNTANT_1), json=eta(number="A-3", status="Cancelled")).json()
    assert "ETA_NOT_VALID" in cancelled["invoice"]["invoice"]["extraction_issues"]
    assert cancelled["invoice"]["invoice"]["status"] == "FLAGGED"


def test_same_document_twice_is_refused_and_same_number_is_a_duplicate(client):  # noqa: F811
    [first] = client.post(URL, headers=as_user(ACCOUNTANT_1), json=eta()).json()
    [again] = client.post(URL, headers=as_user(ACCOUNTANT_1), json=eta()).json()
    assert not again["ok"] and f"invoice {first['invoice']['invoice']['id']}" in again["errors"][0]
    [same_no] = client.post(URL, headers=as_user(ACCOUNTANT_1), json=eta(tax="282.00", total="2300.00",
                                                                     lines=(("Internet", "1", "2018", "2300.00"),))
                            ).json()
    inv = same_no["invoice"]["invoice"]
    assert inv["status"] == "FLAGGED" and inv["duplicate_of"] == first["invoice"]["invoice"]["id"]


def test_unknown_issuer_is_noted_and_a_batch_reports_each_document(client):  # noqa: F811
    bad = eta(number="B-2")
    del bad["internalID"]
    r = client.post(URL, headers=as_user(ACCOUNTANT_1), json={"documents": [eta(number="B-1", issuer="New Supplier"), bad]})
    first, second = r.json()
    assert first["ok"] and first["invoice"]["invoice"]["extraction_issues"] == ["UNKNOWN_VENDOR"]
    assert not second["ok"] and any("internalID" in e for e in second["errors"])


def test_only_accountants_and_admins_import(client):  # noqa: F811
    for who in (VIEWER, APPROVER_USER):
        assert client.post(URL, headers=as_user(who), json=eta()).status_code == 403
    assert client.post(URL, headers=as_user(ACCOUNTANT_1), json=[]).status_code == 422
