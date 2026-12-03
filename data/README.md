# data/ (owner: M4 Ziad)

No real or downloaded datasets are committed, and none is used by the services today: the risk service is rule-based
(`services/risk/README.md`), so there is no fraud model to train yet.

What is here: the scripts that generate the fully synthetic invoice sets used for the OCR benchmark and the tests.

| Script | Makes | Output |
|---|---|---|
| `scripts/generate_synthetic_invoices.py` (+ `render_synthetic_invoices.ps1`) | 50 simple invoices with ground truth (duplicates, high-value and account-mismatch cases) | `tests/fixtures/synthetic/invoices/`, `manifest.json` |
| `scripts/generate_varied_synthetic_invoices.py` (+ `render_varied_synthetic_invoices.ps1`) | 30-invoice stress sets with varied layouts and scan quality | `tests/fixtures/synthetic/varied_invoices*/` |

Both need Windows PowerShell 5.1 and Pillow; see `tests/fixtures/synthetic/README.md`. The benchmark that reads them is
`eval/ocr_benchmark.py` (`eval/README.md`, results in `eval/OCR_BENCHMARK.md`).
