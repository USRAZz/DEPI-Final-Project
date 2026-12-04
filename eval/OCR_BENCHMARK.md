# OCR and invoice extraction benchmark

## Dataset

130 one-page, image-only synthetic invoices. Each set has a `manifest.json`, which is the only ground truth.

| Set | Count | Main use |
|---|---:|---|
| `tests/fixtures/synthetic/invoices/` | 50 | Baseline fields and duplicate/account-risk cases; one line item each |
| `tests/fixtures/synthetic/varied_invoices/` | 30 | Ten layouts, Arabic/English/mixed text, clean/moderate/hard images |
| `tests/fixtures/synthetic/varied_invoices_2/` | 30 | Second varied set with new suppliers and values |
| `tests/fixtures/synthetic/clear_invoices_20/` | 20 | Clear full-resolution pages with several line items |

The score is a structured field-hit rate (supplier, invoice number, date, tax id, PO, account, subtotal, tax, total,
and per-line description, quantity, unit price, line total). The manifests hold field labels, not a full
transcription, so full-page CER/WER is not reported. Comparison uses Unicode NFC, whitespace and punctuation
folding and Arabic digit forms; a strict score is kept next to it. These are synthetic-fixture numbers, not an
accuracy guarantee on real Egyptian invoices.

## Engine choice

Same 130 PDFs, same machine, original images:

| Engine | Field hits | Time/page |
|---|---:|---:|
| Tesseract `ara+eng`, PSM 6 | 1,607/2,032 (79.1%) | 0.39 s |
| Tesseract, PSM 11 | 1,386/2,032 (68.2%) | 0.36 s |
| PaddleOCR PP-OCRv5 | **1,904/2,032 (93.7%)** | 2.48 s |

Full-page enhancement (grayscale, autocontrast, upscale, sharpen) helped Tesseract by 1.4 points and cost PaddleOCR
0.8 points at 4x the time, so PaddleOCR runs on the original image.

## PaddleOCR configuration

| Configuration | All fields | Arabic vendor names | Time/page |
|---|---:|---:|---:|
| One model per language | 1,907/2,032 (93.8%) | 69/88 (78.4%) | 2.48 s |
| + right-to-left box order for Arabic rows | 1,912/2,032 (94.1%) | 79/88 (89.8%) | 2.55 s |
| + Arabic and English models on Arabic/mixed pages | 1,955/2,032 (96.2%) | 79/88 (89.8%) | 3.20 s |
| + sharpened 2x supplier-header crop (default) | **1,959/2,032 (96.4%)** | **86/88 (97.7%)** | 4.61 s |

The English model recovers Latin digits and ids on Arabic pages. Two opt-in passes exist in `eval/ocr_benchmark.py`:
`--paddle-item-crop-pass` (96.5% to 96.7%, about 2x the time) and `--paddle-focused-fields-pass`. Neither is on by
default because the gain is small next to the cost.

## What the service runs

`services/extractor/app/ocr.py`, scored on all 130 invoices:

| Service configuration | Field hits | Vendor | Tax | Descriptions | Time/page |
|---|---:|---:|---:|---:|---:|
| 200 dpi render, full page ar + en | 1,962/2,032 (96.6%) | 124/130 | 129/130 | 171/228 | 11.24 s |
| Embedded scan + header pass, group merge, amount fix | **1,969/2,032 (96.9%)** | **130/130** | **130/130** | 168/228 | 9.24 s |

The header crop and the full page are merged as groups of overlapping boxes read right to left; the crop wins only
when the full page mixed a Latin letter into Arabic or its mean score is higher by `HEADER_MARGIN` = 0.05.
Amount-shaped tokens get `B O o S l I` read as digits. Every field outside the item table now matches on all 130.

The remaining misses are Arabic item descriptions on small, low-resolution scans (about 96 dpi, table lines 10 to
23 px tall): the strokes are not in the image. Line-crop re-reads, stroke thickening, higher render dpi and local
vision LLMs did not fix them.

## Optional second reading of Arabic tables (`OCR_ARABIC_REREAD=qari`)

[QARI-OCR v0.3](https://huggingface.co/NAMAA-Space/Qari-OCR-v0.3-VL-2B-Instruct) reads the item table again on
pages whose weakest Arabic line scored under `REREAD_SCORE` = 0.8. Its text is added after a marker line with
amounts removed, so every number still comes from PaddleOCR.

| On the 26 low-resolution pages | All fields | Arabic descriptions | Time |
|---|---:|---:|---:|
| PaddleOCR only | 455/518 | 11/71 | |
| + QARI v0.3 | 474/518 | 30/71 | 10.9 s per re-read page |

On all 130 invoices it raises field hits from 96.9% to 97.7% and changes no non-description field. At the LLM
extraction step it lifted line descriptions from 59/106 to 71/106 on the 41 gated pages. It is off by default:
it adds a 4.5 GB model, torch and transformers, and needs a GPU to be practical. Qwen3-VL-4B was also tried; it
reads more words but rewrites them into plausible synonyms, which the LLM then prefers, so QARI v0.3 stays.

## Extractor prompt

`prompts/extractor_v4.md` is the default. Its vendor rule ignores page banners and watermarks and returns one name;
a bilingual item line comes back in one language only. On the PaddleOCR text of all 130 invoices with a local
`gemma4:12b`:

| 130 invoices | Earlier prompt | v4 |
|---|---:|---:|
| Vendor (of 130) | 106 | **122** |
| Line descriptions (of 228) | 165 | **177** |
| All fields (of 1,236) | 1,146 | **1,175** |
| Failed pages | 0 | 0 |

Invoice number, date, subtotal and total are 130/130. These runs used local models; local thinking models must
run with thinking turned off, or long replies come back empty.

## Reproduce

```powershell
python -m pip install -r eval/requirements-ocr.txt
python eval/ocr_benchmark.py --engine paddleocr --set all
python eval/ocr_benchmark.py --engine tesseract --set all
```

Results go to the git-ignored `eval/results/`.
