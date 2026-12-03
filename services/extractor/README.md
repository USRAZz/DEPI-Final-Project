# services/extractor — Quarantined Extractor

**Owner:** M2 (Yossra) · **Local port:** 8004

Reads untrusted invoices (PDF/image), runs OCR, and asks an isolated LLM (no tools) for the fixed `InvoiceData` schema.
Anything outside the schema fails validation (`extra="forbid"`) → status NEEDS-REVIEW. The agent never sees raw text.

**Endpoints:** `POST /v1/extract` (file → `InvoiceData`), `GET /health`
**Prompt:** `prompts/extractor_v4.md` (P-02; default since v2 to v4 fixed vendor names and two-language item lines, `PROMPT_VERSION_EXTRACTOR=v1` pins the old one)

Run alone: `pip install -e ../../contracts -r requirements-dev.txt && uvicorn app.main:app --reload --port 8004 && pytest`

**OCR:** `OCR_ENGINE=paddleocr` (default, best on Arabic; in the Docker image), `tesseract` (`TESSERACT_CMD` on
Windows) or `vision` (sends the unmasked image to the LLM, only with `OCR_VISION_ALLOW_UNMASKED=true`). Text-layer PDFs
are read without OCR. Without an LLM key the answer is `NEEDS-REVIEW` with `LLM_UNAVAILABLE`, and a person fills in
the fields on the review screen. Benchmark: `eval/OCR_BENCHMARK.md`.

**No sign-in:** the endpoint trusts its caller (the api). Port 8004 is published on every interface in the default
compose file; keep it on a trusted machine (production publishes only the api).
