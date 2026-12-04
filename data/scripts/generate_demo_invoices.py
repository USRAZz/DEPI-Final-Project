"""Render the demo invoices the sample data points at: services/api/app/demo_invoices/.

The demo set is all 130 of the team's synthetic invoices, from four sets in tests/fixtures/synthetic/:

    manifest.json        50  ten vendors (PDFs in invoices/):, duplicate pairs, high-value cases, bank-detail mismatches
    varied_invoices/     30  three vendors, clean / moderate / hard scans (blur, skew, JPEG noise)
    varied_invoices_2/   30  three more vendors, the same three scan qualities
    clear_invoices_20/   20  five vendors, clean multi-line invoices (the newest: they arrive by e-mail)

Same vendors, invoice numbers, amounts, languages and layouts. Three things change so the invoices work
inside the running product:

- IBANs: the OCR sets use deliberately invalid placeholders (EG00TEST...). The product only accepts Egyptian
  IBANs with valid check digits, so every vendor gets a fake IBAN that passes the mod-97 check, and every
  mismatch invoice a second one (the "new" account a fraudster would ask to be paid into).
- Dates: moved forward per set, so the demo shows July to early December 2026 and nothing is dated after
  the demo day (2026-12-04).
- Labels: the varied sets have no expected_label. Hard scans dated in the last month are left for a person
  to check (low_quality_review), and two of the newest invoices ask to be paid into an unknown account.

The OCR fixture sets themselves are not touched: their manifests stay the ground truth for the OCR evaluation.

    python data/scripts/generate_demo_invoices.py

Requires Windows PowerShell 5.1 (the team's renderers) and Pillow.
All names, numbers and accounts are invented: never use these for payment or tax filing.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SYNTHETIC = ROOT / "tests" / "fixtures" / "synthetic"
OUT = ROOT / "services" / "api" / "app" / "demo_invoices"
DEMO_DAY = date(2026, 12, 4)
REVIEW_FROM = date(2026, 11, 7)  # hard scans dated after this still wait for a person
# folder, renderer, date shift. The shifts keep every set before DEMO_DAY and in story order.
SETS = [
    ("invoices", "render_synthetic_invoices.ps1", 180),
    ("varied_invoices", "render_varied_synthetic_invoices.ps1", 180),
    ("varied_invoices_2", "render_varied_synthetic_invoices.ps1", 150),
    ("clear_invoices_20", "render_varied_synthetic_invoices.ps1", 85),
]
# The newest invoice of these vendors asks to be paid into an account nobody has seen (a planted mismatch).
PLANTED_MISMATCH = {"Bedaya Printing Est.", "Rawabi Factory"}
# fake bank codes (4 digits) so the accounts look like they sit at different banks
BANKS = [("NBE", "0019"), ("CIB", "0010"), ("Banque Misr", "0002"), ("QNB", "0037"), ("AAIB", "0028")]
NOTICE = "Synthetic test data; not valid for payment or tax filing."


def eg_iban(bank: str, branch: int, account: int) -> str:
    """EG + check digits + bank (4) + branch (4) + account (17): 29 characters, valid mod-97."""
    bban = f"{bank}{branch:04d}{account:017d}"
    check = 98 - int(bban + "141600") % 97  # E=14, G=16, check digits as 00
    return f"EG{check:02d}{bban}"


def vendor_iban(vendor_index: int) -> tuple[str, str]:
    name, code = BANKS[vendor_index % len(BANKS)]
    return name, eg_iban(code, 100 + vendor_index, 2_630_180_000 + vendor_index * 7_919)


def new_iban(record_no: int) -> str:
    """The unknown account a bank-detail mismatch invoice asks to be paid into."""
    return eg_iban("0003", 9000 + record_no, 1_790_711_000 + record_no * 104_729)


def demo_records() -> list[dict[str, object]]:
    """All 130 invoices in one list, every record in the 50-invoice set's shape plus set and quality_tier."""
    rows: list[dict[str, object]] = []
    vendor_index: dict[str, int] = {}
    for folder, _, shift in SETS:
        manifest = SYNTHETIC / ("manifest.json" if folder == "invoices" else f"{folder}/manifest.json")
        source = json.loads(manifest.read_text(encoding="utf-8"))["records"]
        newest = {}  # vendor -> id of its newest invoice in this set
        for r in source:
            if folder != "invoices":
                newest[r["vendor_name_en"]] = r["id"]
        for r in source:
            no = len(rows) + 1
            if folder == "invoices":
                index = int(r["vendor_index"])
                label = str(r["expected_label"])
            else:
                index = vendor_index.setdefault(str(r["vendor_name_en"]), 10 + len(vendor_index))
                label = "normal"
            moved = date.fromisoformat(str(r["invoice_date"])) + timedelta(days=shift)
            tier = str(r.get("quality_tier", "clean"))
            if folder != "invoices":
                if r["vendor_name_en"] in PLANTED_MISMATCH and newest[r["vendor_name_en"]] == r["id"]:
                    label = "bank_account_mismatch_review"
                elif tier == "hard" and moved > REVIEW_FROM:
                    label = "low_quality_review"
            bank, master = vendor_iban(index)
            rows.append({
                **r,
                "set": folder,
                "quality_tier": tier,
                "vendor_index": index,
                "invoice_date": moved.isoformat(),
                "expected_label": label,
                "duplicate_of": r.get("duplicate_of"),
                "data_notice": NOTICE,
                "vendor_bank": bank,
                "vendor_master_iban": master,
                "invoice_iban": new_iban(no) if label == "bank_account_mismatch_review" else master,
            })
    assert all(date.fromisoformat(str(r["invoice_date"])) <= DEMO_DAY for r in rows), "an invoice after the demo day"
    assert len({r["id"] for r in rows}) == len(rows), "manifest ids must be unique"
    return rows


def render(powershell: str, rows: list[dict[str, object]], work: Path) -> None:
    sys.path.insert(0, str(Path(__file__).parent))
    from generate_varied_synthetic_invoices import degrade_image  # the team's blur / skew / JPEG step

    for folder, renderer, _ in SETS:
        part = [r for r in rows if r["set"] == folder]
        manifest = work / f"{folder}.json"
        manifest.write_text(json.dumps({"records": part}, ensure_ascii=False), encoding="utf-8")
        out = work / folder
        subprocess.run([powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        str(ROOT / "data" / "scripts" / renderer), "-Manifest", str(manifest),
                        "-OutputDirectory", str(out)], check=True)
        for row in part:
            png = out / (Path(str(row["file"])).stem + ".png")
            target = OUT / str(row["file"])
            if folder == "invoices":
                with Image.open(png) as image:
                    image.convert("RGB").save(target, "PDF", resolution=120)
            else:
                degrade_image(png, target, str(row["quality_tier"]),
                              float(row.get("simulated_rotation_degrees") or 0), int(str(row["id"]).split("-")[-1]))


def main() -> None:
    powershell = shutil.which("powershell")
    if not powershell:
        raise SystemExit("This generator needs Windows PowerShell 5.1 (the team's invoice renderers).")
    rows = demo_records()
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.pdf"):
        old.unlink()
    (OUT / "manifest.json").write_text(json.dumps({
        "dataset": "SecureFin demo invoices",
        "version": "2.0",
        "source": "tests/fixtures/synthetic (all four sets; valid fake IBANs; dates moved before 2026-12-04)",
        "count": len(rows),
        "synthetic_only": True,
        "license": "CC0-1.0",
        "records": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    work = ROOT / ".tmp-synthetic-invoices"
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="securefin-demo-", dir=work) as temp_name:
        render(powershell, rows, Path(temp_name))
    print(f"Created {len(rows)} demo invoices in {OUT}")


if __name__ == "__main__":
    main()
