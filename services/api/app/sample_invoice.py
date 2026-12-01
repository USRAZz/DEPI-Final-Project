"""A one-page PDF for a sample invoice, so every invoice in the demo has a file to show.

Plain PDF operators (no extra library): Helvetica text, lines and a filled header band. The output is the same
bytes for the same input (no timestamps), so the file hash stays stable across runs. Latin text only: the sample
vendors have English names; anything outside Latin-1 is replaced so the PDF stays valid.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

VAT = Decimal("0.14")
CENT = Decimal("0.01")
W, H = 595, 842  # A4 in points


def _text(s: str) -> str:
    s = s.encode("latin-1", "replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _money(v: Decimal) -> str:
    return f"{v:,.2f}"


def _width(s: str, size: float) -> float:
    return len(s) * size * 0.5  # close enough for right-aligning digits in Helvetica


class _Page:
    def __init__(self) -> None:
        self.ops: list[str] = []

    def text(self, x: float, y: float, s: str, size: float = 10, bold: bool = False, gray: float = 0.1,
             right: bool = False) -> None:
        if right:
            x -= _width(s, size)
        font = "F2" if bold else "F1"
        self.ops.append(f"BT /{font} {size} Tf {gray} g {x:.1f} {y:.1f} Td ({_text(s)}) Tj ET")

    def rect(self, x: float, y: float, w: float, h: float, fill: tuple[float, float, float]) -> None:
        self.ops.append(f"{fill[0]} {fill[1]} {fill[2]} rg {x} {y} {w} {h} re f")

    def line(self, x1: float, y1: float, x2: float, y2: float, gray: float = 0.8, width: float = 0.8) -> None:
        self.ops.append(f"{gray} G {width} w {x1} {y1} m {x2} {y2} l S")


def render(*, vendor: str, invoice_no: str, invoice_date: date, total: Decimal, buyer: str,
           description: str = "Goods and services", iban: str | None = None, currency: str = "EGP",
           items: list[tuple[str, Decimal, Decimal]] | None = None, tax: Decimal | None = None,
           title: str = "TAX INVOICE", notes: list[str] | None = None,
           footer: str = "Sample invoice for the SecureFin demo. Not a real document.") -> bytes:
    """The invoice as PDF bytes. Without `tax`, `total` includes 14% VAT (the split is computed from it).
    `items` = (description, quantity, unit price) rows; without them one row carries the subtotal."""
    total = Decimal(total).quantize(CENT)
    if tax is None:
        subtotal = (total / (1 + VAT)).quantize(CENT, ROUND_HALF_UP)
        tax = total - subtotal
    else:
        tax = Decimal(tax).quantize(CENT)
        subtotal = total - tax
    rows = [(d, Decimal(q), Decimal(u)) for d, q, u in items] if items else [(description, Decimal(1), subtotal)]
    p = _Page()
    p.rect(0, H - 90, W, 90, (0.07, 0.36, 0.30))
    p.text(40, H - 52, vendor, size=20, bold=True, gray=1)
    p.text(W - 40, H - 52, title, size=14, bold=True, gray=1, right=True)

    y = H - 140
    for label, value in [("Invoice number", invoice_no), ("Invoice date", invoice_date.isoformat()),
                         ("Currency", currency)]:
        p.text(40, y, label, size=9, gray=0.45)
        p.text(160, y, value, size=11, bold=True)
        y -= 20
    p.text(340, H - 140, "Billed to", size=9, gray=0.45)
    p.text(340, H - 158, buyer, size=11, bold=True)
    p.text(340, H - 174, "Cairo, Egypt", size=10, gray=0.3)

    y = H - 250
    p.rect(40, y - 6, W - 80, 24, (0.93, 0.95, 0.94))
    for x, label, right in [(50, "Description", False), (360, "Qty", True), (450, "Unit price", True),
                            (545, "Amount", True)]:
        p.text(x, y + 2, label, size=9, bold=True, gray=0.3, right=right)
    for desc, qty, unit in rows[:18]:
        y -= 24
        p.text(50, y, desc[:48], size=10)
        p.text(360, y, f"{qty.normalize():f}", size=10, right=True)
        p.text(450, y, _money(unit), size=10, right=True)
        p.text(545, y, _money((qty * unit).quantize(CENT, ROUND_HALF_UP)), size=10, right=True)
    if len(rows) > 18:
        y -= 20
        p.text(50, y, f"... and {len(rows) - 18} more lines", size=9, gray=0.45)
    p.line(40, y - 12, W - 40, y - 12)

    y -= 50
    for label, value, bold in [("Subtotal", subtotal, False), ("VAT", tax, False), ("Total", total, True)]:
        p.text(380, y, label, size=11 if bold else 10, bold=bold, gray=0.1 if bold else 0.35)
        p.text(545, y, f"{currency} {_money(value)}", size=11 if bold else 10, bold=bold, right=True)
        y -= 20
    p.line(370, y + 34, W - 40, y + 34, gray=0.3, width=1)

    if iban:
        p.text(40, 150, "Pay to bank account (IBAN)", size=9, gray=0.45)
        p.text(40, 134, iban, size=11, bold=True)
    for n, note in enumerate((notes or [])[:4]):
        p.text(40, 110 - 13 * n, note[:95], size=8, gray=0.4)
    p.line(40, 50 + 30, W - 40, 80)
    p.text(40, 62, footer[:110], size=8, gray=0.5)
    return _pdf("\n".join(p.ops).encode("latin-1"))


def _pdf(content: bytes) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {W} {H}] /Contents 4 0 R "
         f"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>").encode(),
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
