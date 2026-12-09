"""Signals the extractor hands to the api for the risk service: stable issue codes and OCR confidence."""
import pytest
from PIL import Image

from services.extractor.app import ocr, pipeline
from services.extractor.app.schemas import InvoiceFields
from tests.test_ai_part import CATEGORY, FIELDS, FakeLLM


def _fields(**kw):
    return InvoiceFields(**{"vendor_name": "X", "invoice_number": "1", **kw})


@pytest.mark.parametrize(("kw", "code"), [
    ({"subtotal": 100, "tax_amount": 14, "total_amount": 120}, "TOTAL_MISMATCH"),
    ({"total_amount": 0}, "NON_POSITIVE_TOTAL"),
    ({"subtotal": 100, "total_amount": 100, "line_items": [{"description": "a", "total": 60}]}, "LINE_ITEMS_MISMATCH"),
    ({"total_amount": 10, "invoice_date": "2026-10-10", "due_date": "2026-10-01"}, "DUE_BEFORE_INVOICE"),
    ({"total_amount": 10, "iban": "EG380019000500000000263180003"}, "IBAN_CHECKSUM_INVALID"),
])
def test_each_check_has_a_stable_code(kw, code):
    assert pipeline.check_field_codes(_fields(**kw)) == [code]


def test_messages_are_unchanged_for_existing_callers():
    f = _fields(subtotal=100, tax_amount=14, total_amount=120)
    assert pipeline.check_fields(f) == ["subtotal + tax does not equal total"]


def test_clean_invoice_has_no_codes():
    assert pipeline.check_field_codes(_fields(subtotal=100, tax_amount=14, total_amount=114)) == []


def test_pipeline_returns_codes_and_confidence(tmp_path):
    inv = tmp_path / "inv.txt"
    inv.write_text("Nile Office invoice A-1 total 120 EGP, paper 100 + tax 14", encoding="utf-8")
    bad = {**FIELDS, "total_amount": 120}
    seen = {}
    r = pipeline.process_invoice(inv, llm_extract=FakeLLM(bad), llm_categorize=FakeLLM(CATEGORY), seen=seen)
    assert r.status == "FLAGGED" and "TOTAL_MISMATCH" in r.issue_codes
    assert r.ocr_confidence is None  # .txt input: no OCR ran
    r2 = pipeline.process_invoice(inv, llm_extract=FakeLLM(bad), llm_categorize=FakeLLM(CATEGORY), seen=seen)
    assert "POSSIBLE_DUPLICATE" in r2.issue_codes


def test_pipeline_low_category_confidence_code(tmp_path):
    inv = tmp_path / "inv.txt"
    inv.write_text("Nile Office invoice A-1 total 114 EGP, paper 100 + tax 14", encoding="utf-8")
    low = {**CATEGORY, "confidence": 0.2}
    r = pipeline.process_invoice(inv, llm_extract=FakeLLM(FIELDS), llm_categorize=FakeLLM(low), seen={})
    assert r.issue_codes == ["LOW_CATEGORY_CONFIDENCE"]


def test_image_confidence_uses_the_engine_score(tmp_path, monkeypatch):
    img = tmp_path / "inv.png"
    Image.new("RGB", (20, 20), "white").save(img)
    monkeypatch.setenv("OCR_ENGINE", "tesseract")
    monkeypatch.setitem(ocr.ENGINES, "tesseract", lambda im: ("text", 0.42))
    assert ocr.extract_text_and_confidence(img) == ("text", 0.42)


def test_paddleocr_is_the_default_engine(tmp_path, monkeypatch):
    img = tmp_path / "inv.png"
    Image.new("RGB", (20, 20), "white").save(img)
    monkeypatch.delenv("OCR_ENGINE", raising=False)
    monkeypatch.setitem(ocr.ENGINES, "paddleocr", lambda im: ("paddle text", 0.97))
    assert ocr.extract_text_and_confidence(img) == ("paddle text", 0.97)


def test_vision_engine_refused_without_explicit_opt_in(tmp_path, monkeypatch):
    img = tmp_path / "inv.png"
    Image.new("RGB", (20, 20), "white").save(img)
    monkeypatch.setenv("OCR_ENGINE", "vision")
    monkeypatch.delenv("OCR_VISION_ALLOW_UNMASKED", raising=False)
    with pytest.raises(RuntimeError, match="unmasked"):
        ocr.extract_text_and_confidence(img)


def test_arabic_boxes_are_read_right_to_left_per_line():
    # two words on one line (x left->right: "B" then "A") and one word on the next line
    texts, boxes = ["B", "A", "C"], [[0, 0, 10, 10], [20, 0, 30, 10], [0, 30, 10, 40]]
    assert ocr.order_boxes(texts, boxes, right_to_left=True) == ["A B", "C"]
    assert ocr.order_boxes(texts, boxes, right_to_left=False) == ["B A", "C"]


class CapturingLLM(FakeLLM):
    def structured(self, messages, schema, *, retries=1, budget=None):
        self.seen = messages
        return super().structured(messages, schema, retries=retries, budget=budget)


def test_iban_and_tax_id_are_read_by_code_and_never_sent_to_the_llm(tmp_path):
    inv = tmp_path / "inv.txt"
    inv.write_text("Nile Office invoice A-1 total 114 EGP\nTax Reg. No: 123-456-789\n"
                   "IBAN: EG38 0019 0005 0000 0000 2631 8000 2\nPhone 01012345678", encoding="utf-8")
    llm = CapturingLLM({**FIELDS, "iban": None})
    r = pipeline.process_invoice(inv, llm_extract=llm, llm_categorize=FakeLLM(CATEGORY), seen={})
    sent = llm.seen[-1]["content"]
    assert "[IBAN]" in sent and "[TAX_ID]" in sent and "[PHONE]" in sent
    assert "2631" not in sent and "123-456-789" not in sent and "01012345678" not in sent
    assert r.fields.iban == "EG380019000500000000263180002" and r.fields.tax_id == "123456789"


def test_invalid_iban_on_the_invoice_is_flagged(tmp_path):
    inv = tmp_path / "inv.txt"
    inv.write_text("Nile Office invoice A-1 total 114 EGP\nIBAN: EG38 0019 0005 0000 0000 2631 8000 3",
                   encoding="utf-8")
    r = pipeline.process_invoice(inv, llm_extract=CapturingLLM({**FIELDS, "iban": None}),
                                 llm_categorize=FakeLLM(CATEGORY), seen={})
    assert r.fields.iban == "EG380019000500000000263180003"
    assert "IBAN_CHECKSUM_INVALID" in r.issue_codes


def test_paddle_output_is_merged_from_both_models(monkeypatch):
    models = {
        "ar": FakePaddle({"rec_texts": ["مصنع", "النيل"], "rec_scores": [0.9, 0.8],
                          "rec_boxes": [[0, 0, 10, 10], [20, 0, 30, 10]]}),
        "en": FakePaddle({"rec_texts": ["INV-1"], "rec_scores": [1.0], "rec_boxes": [[0, 20, 10, 30]]}),
    }
    monkeypatch.setattr(ocr, "_paddle_model", lambda lang: models[lang])
    text, conf = ocr._paddle(Image.new("RGB", (40, 40), "white"))
    assert text == "النيل مصنع\nINV-1" and conf == 0.9  # header pass read the same words: no duplicates


def test_header_pass_fixes_latin_letter_inside_arabic(monkeypatch):
    full = {"rec_texts": ["مصiع"], "rec_scores": [0.7], "rec_boxes": [[0, 0, 10, 10]]}
    header = {"rec_texts": ["مصنع"], "rec_scores": [0.95], "rec_boxes": [[0, 0, 10, 10]]}
    models = {"ar": FakePaddle(full, header=header), "en": FakePaddle({"rec_texts": [], "rec_boxes": []})}
    monkeypatch.setattr(ocr, "_paddle_model", lambda lang: models[lang])
    text, _ = ocr._paddle(Image.new("RGB", (40, 40), "white"))
    assert text == "مصنع"


def test_header_words_do_not_replace_a_whole_phrase():
    # STRESS3-013: the full page read one box, the crop read three word boxes, one of them surer
    full = [("شركة المرسى للخدمات", [924, 238, 1176, 289], 0.974)]
    crop = [("المرسى", [1019, 246, 1106, 285], 0.919), ("شركة", [1102, 245, 1170, 281], 0.996),
            ("للخدمات", [932, 248, 1019, 277], 0.995)]
    merged = ocr.merge_header(full, crop, page_height=1600)
    assert [t for t, _ in merged] == ["شركة المرسى للخدمات"]


def test_header_crop_needs_a_clear_margin():
    # STRESS-022: the crop dropped a letter ('السنبة') but scored a little higher
    full = [("شركة السنبلة للتجارة", [807, 247, 1000, 280], 0.953)]
    crop = [("شركة السنبة للتجارة", [802, 242, 1003, 285], 0.983)]
    assert [t for t, _ in ocr.merge_header(full, crop, page_height=1600)] == ["شركة السنبلة للتجارة"]


def test_letters_inside_amounts_are_fixed():
    assert ocr.fix_numbers("1,521.B0 EGP VAT 14%") == "1,521.80 EGP VAT 14%"
    assert ocr.fix_numbers("INV-2026-0042 SO20260000001234") == "INV-2026-0042 SO20260000001234"


def test_reread_only_when_an_arabic_table_line_is_weak():
    def payload(score):  # one header word (ignored however weak) and one Arabic table line
        return [{"rec_texts": ["شركة", "خمة صيانة"], "rec_scores": [0.1, score],
                 "rec_boxes": [[0, 10, 50, 30], [0, 900, 50, 920]]}]
    assert ocr.needs_reread(payload(0.6), page_height=1600)
    assert not ocr.needs_reread(payload(0.95), page_height=1600)


def test_qari_reread_is_added_after_paddle_text_only_when_enabled(monkeypatch):
    empty = {"rec_texts": [], "rec_scores": [], "rec_boxes": []}
    ar = FakePaddle({"rec_texts": ["خمة صيانة"], "rec_scores": [0.5], "rec_boxes": [[0, 30, 10, 38]]}, header=empty)
    monkeypatch.setattr(ocr, "_paddle_model", lambda lang: ar if lang == "ar" else FakePaddle(empty))
    monkeypatch.setattr(ocr, "qari_table_lines", lambda img: ["خدمة صيانة"])
    monkeypatch.setenv("OCR_ARABIC_REREAD", "qari")
    text, _ = ocr._paddle(Image.new("RGB", (40, 40), "white"))
    assert text.splitlines() == ["خمة صيانة", ocr.REREAD_MARKER, "خدمة صيانة"]
    monkeypatch.delenv("OCR_ARABIC_REREAD")
    assert ocr._paddle(Image.new("RGB", (40, 40), "white"))[0] == "خمة صيانة"  # off by default


def test_amount_tokens_are_dropped_from_the_second_reading():
    line = "خدمة صيانة 5 1,250.00 6,250.00 ج.م"
    assert " ".join(w for w in line.split() if not ocr._AMOUNT.fullmatch(w)) == "خدمة صيانة"


def test_empty_llm_reply_fails_the_invoice_instead_of_crashing(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from ai_core.llm import LLM
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    llm = LLM("openai", "m")
    out_of_tokens = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=""), finish_reason="length")])
    monkeypatch.setattr(llm, "_create", lambda kw: out_of_tokens)
    inv = tmp_path / "inv.txt"
    inv.write_text("Nile Office invoice A-1 total 114 EGP, paper 100 + tax 14", encoding="utf-8")
    r = pipeline.process_invoice(inv, llm_extract=llm, llm_categorize=FakeLLM(CATEGORY), seen={})
    assert r.status == "FAILED" and "ran out of tokens" in r.issues[0]


def test_empty_llm_reply_is_asked_again_once(monkeypatch):
    from types import SimpleNamespace

    from pydantic import BaseModel

    from ai_core.llm import LLM

    class One(BaseModel):
        a: int

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    llm = LLM("openai", "m")
    def reply(text, why):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text), finish_reason=why)])

    replies = [reply("", "length"), reply('{"a": 1}', "stop")]
    monkeypatch.setattr(llm, "_create", lambda kw: replies.pop(0))
    assert llm.structured([{"role": "user", "content": "x"}], One).a == 1 and not replies

class FakePaddle:
    """Returns page-pixel boxes; for the 2x header crop it returns them in crop pixels, like PaddleOCR."""

    def __init__(self, payload, header=None):
        self.payload, self.header = payload, header or payload

    def predict(self, arr):
        if arr.shape[0] == 40:  # the full test page
            return [_Res(self.payload)]
        boxes = [[v * ocr.HEADER_SCALE for v in b] for b in self.header.get("rec_boxes", [])]
        return [_Res({**self.header, "rec_boxes": boxes})]


class _Res:
    def __init__(self, payload):
        self.json = {"res": payload}


def test_extractor_prompt_defaults_to_v4(monkeypatch):
    from ai_core.prompts import load_prompt
    monkeypatch.delenv("PROMPT_VERSION_EXTRACTOR", raising=False)
    monkeypatch.delenv("PROMPT_VERSION", raising=False)
    assert "ONE language only" in load_prompt("extractor", json_schema="{}")
    load_prompt("categorize", categories="a", json_schema="{}")  # other prompts still default to v1


def test_ocr_failure_has_a_code(tmp_path, monkeypatch):
    """An unreadable image must say why, so the reviewer sees it (no OCR engine on the host, blank scan)."""
    inv = tmp_path / "inv.png"
    Image.new("RGB", (50, 50), "white").save(inv)

    def boom(_path):
        raise RuntimeError("tesseract is not installed")
    monkeypatch.setattr(pipeline, "extract_text_and_confidence", boom)
    assert pipeline.process_invoice(inv, seen={}).issue_codes == ["OCR_FAILED"]
    monkeypatch.setattr(pipeline, "extract_text_and_confidence", lambda _p: ("  ", None))
    assert pipeline.process_invoice(inv, seen={}).issue_codes == ["OCR_FAILED"]


def test_vision_ocr_falls_back_only_to_vision_models(monkeypatch):
    """LLM_FALLBACK_PROVIDERS holds text-only models; the image goes only to OCR_FALLBACK_PROVIDERS."""
    from ai_core import llm as llm_mod
    for k, v in {"OCR_VISION_ALLOW_UNMASKED": "true", "OCR_PROVIDER": "groq", "OCR_MODEL": "vision-a",
                 "GROQ_API_KEY": "k", "OPENROUTER_API_KEY": "k", "OPENROUTER_MODEL": "openrouter/free",
                 "LLM_FALLBACK_PROVIDERS": "groq:text-only", "OCR_FALLBACK_PROVIDERS": "openrouter"}.items():
        monkeypatch.setenv(k, v)
    seen = {}

    def fake_chat(self, messages, **kw):
        seen["chain"] = [(self.provider, self.model)] + [(f.provider, f.model) for f in self.fallbacks]
        seen["has_image"] = messages[0]["content"][1]["type"] == "image_url"
        return "INVOICE SF-1001 total 1,425.00"
    monkeypatch.setattr(llm_mod.LLM, "chat", fake_chat)
    text, conf = ocr._vision(Image.new("RGB", (40, 40), "white"))
    assert text.startswith("INVOICE") and conf is None and seen["has_image"]
    assert seen["chain"] == [("groq", "vision-a"), ("openrouter", "openrouter/free")]


def test_vision_ocr_is_refused_unless_allowed(monkeypatch):
    monkeypatch.delenv("OCR_VISION_ALLOW_UNMASKED", raising=False)
    with pytest.raises(RuntimeError, match="OCR_VISION_ALLOW_UNMASKED"):
        ocr._vision(Image.new("RGB", (40, 40), "white"))


@pytest.mark.parametrize("message", [
    "Error code: 400 - Failed to validate JSON. See 'failed_generation'",
    "Error code: 400 - Tool choice is none, but model called a tool",  # gpt-oss invents a tool call
])
def test_output_the_provider_rejects_goes_to_the_next_model(monkeypatch, message):
    """Groq's 400 for the model's own bad output is the model's fault, not the request's: the fallback model answers."""
    from types import SimpleNamespace

    import httpx
    from openai import BadRequestError

    from ai_core import llm as llm_mod
    from ai_core.llm import LLM

    monkeypatch.setenv("GROQ_API_KEY", "k")
    first, second = LLM("groq", "model-a"), LLM("groq", "model-b")
    first.fallbacks = [second]
    rejected = BadRequestError(message,
                               response=httpx.Response(400, request=httpx.Request("POST", "http://x")), body=None)

    def refuse(kw):
        raise rejected

    def answer(kw):
        return SimpleNamespace(model="model-b", choices=[SimpleNamespace(
            message=SimpleNamespace(content='{"a": 1}'), finish_reason="stop")])
    monkeypatch.setattr(first, "_create", refuse)
    monkeypatch.setattr(second, "_create", answer)
    assert first.chat([{"role": "user", "content": "x"}], json_mode=True) == '{"a": 1}'
    assert llm_mod._quota_until.get(first.quota_key, 0) == 0  # not marked as out of quota
    first.fallbacks = []
    try:
        first.chat([{"role": "user", "content": "x"}])
        raise AssertionError("expected the 400 without a fallback")
    except BadRequestError:
        pass
