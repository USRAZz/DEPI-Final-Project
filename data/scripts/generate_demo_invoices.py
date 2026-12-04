"""Render the demo invoices the sample data points at: services/api/app/demo_invoices/.

The demo set is the team's 50-invoice synthetic set (tests/fixtures/synthetic/manifest.json): the same ten
vendors, invoice numbers, amounts, languages, duplicate pairs, high-value cases and bank-detail mismatches.
Two things change so the invoices work inside the running product:

- IBANs: the OCR set uses deliberately invalid placeholders (EG00TEST...). The product only accepts Egyptian
  IBANs with valid check digits, so every vendor gets a fake IBAN that passes the mod-97 check, and every
  mismatch invoice a second one (the "new" account a fraudster would ask to be paid into).
- Dates: moved forward 180 days (July to November 2026), so the demo shows recent activity.

The OCR fixture set itself is not touched: its manifest stays the ground truth for the OCR evaluation.

    python data/scripts/generate_demo_invoices.py

Requires Windows PowerShell 5.1 (the team's renderer, render_synthetic_invoices.ps1) and Pillow.
All names, numbers and accounts are invented: never use these for payment or tax filing.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from datetime import date, timedelta
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "tests" / "fixtures" / "synthetic" / "manifest.json"
OUT = ROOT / "services" / "api" / "app" / "demo_invoices"
SHIFT = timedelta(days=180)
# fake bank codes (4 digits) so the accounts look like they sit at different banks
BANKS = [("NBE", "0019"), ("CIB", "0010"), ("Banque Misr", "0002"), ("QNB", "0037"), ("AAIB", "0028")]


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
    source = json.loads(SOURCE.read_text(encoding="utf-8"))["records"]
    rows = []
    for no, r in enumerate(source, start=1):
        bank, master = vendor_iban(int(r["vendor_index"]))
        mismatch = r["expected_label"] == "bank_account_mismatch_review"
        rows.append({
            **r,
            "invoice_date": (date.fromisoformat(str(r["invoice_date"])) + SHIFT).isoformat(),
            "vendor_bank": bank,
            "vendor_master_iban": master,
            "invoice_iban": new_iban(no) if mismatch else master,
        })
    return rows


def main() -> None:
    powershell = shutil.which("powershell")
    if not powershell:
        raise SystemExit("This generator needs Windows PowerShell 5.1 (the team's invoice renderer).")
    rows = demo_records()
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = OUT / "manifest.json"
    manifest.write_text(json.dumps({
        "dataset": "SecureFin demo invoices",
        "version": "1.0",
        "source": "tests/fixtures/synthetic/manifest.json (same invoices; valid fake IBANs; dates +180 days)",
        "count": len(rows),
        "synthetic_only": True,
        "license": "CC0-1.0",
        "records": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    work = ROOT / ".tmp-synthetic-invoices"
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="securefin-demo-", dir=work) as temp_name:
        temp = Path(temp_name)
        subprocess.run([powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        str(ROOT / "data" / "scripts" / "render_synthetic_invoices.ps1"),
                        "-Manifest", str(manifest), "-OutputDirectory", str(temp)], check=True)
        for row in rows:
            with Image.open(temp / (Path(str(row["file"])).stem + ".png")) as image:
                image.convert("RGB").save(OUT / str(row["file"]), "PDF", resolution=120)
    print(f"Created {len(rows)} demo invoices in {OUT}")


if __name__ == "__main__":
    main()
