"""Policy retrieval for the assistant's search_policies tool (the "RAG" step of the plan, no embeddings).

The company's policies are YAML files under policies/ (owner: Anan). They are cut into chunks (one rule, or one
setting with its section path), and a question is matched with BM25 over normalized words:

- Arabic letters are folded (أ/إ/آ -> ا, ى -> ي, ة -> ه), diacritics and tatweel removed, "ال" / "و" prefixes
  dropped, Arabic-Indic digits read as 0-9;
- a small bilingual glossary adds the English policy words for an Arabic question (and the other way), because the
  policy files are in English and users ask in Arabic.

Each hit carries its source file and rule id, so the assistant can cite it. Everything runs in process: no model, no
network, the same answer every time.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
FOLDS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
STOP = {
    "the", "a", "an", "of", "to", "in", "on", "for", "is", "are", "be", "and", "or", "it", "this", "that", "what",
    "how", "do", "does", "can", "we", "i", "our", "my", "any", "with", "by", "at", "after", "before", "need", "needs",
    "من", "في", "على", "الي", "الى", "ان", "او", "هل", "ما", "ايه", "اي", "كام", "كم", "لو", "عن", "مع", "ده", "دي",
    "هو", "هي", "احنا", "انا", "عشان", "لازم", "يعني", "بتاع", "بتاعه", "اللي", "الذي", "التي", "كل", "بعد", "قبل",
}
# Arabic word (folded, without "ال") -> English policy words it means. Plurals and colloquial forms included.
GLOSSARY = {
    "دفع": "payment pay", "دفعه": "payment", "مدفوعات": "payment", "تحويل": "payment transfer",
    "موافقه": "approval approve approver", "اعتماد": "approval approve", "موافقات": "approval", "يوافق": "approve",
    "يعتمد": "approve", "معتمد": "approver", "معتمدين": "approver approvers", "شخصين": "two approvers distinct",
    "اتنين": "two", "اثنين": "two", "مبلغ": "amount", "قيمه": "amount", "حد": "threshold limit", "حدود": "limit",
    "فوق": "above gt", "اكتر": "above", "اكثر": "above", "جنيه": "egp", "مورد": "vendor", "موردين": "vendor",
    "حساب": "bank account iban", "بنكي": "bank iban", "ايبان": "iban", "تغيير": "change", "تعديل": "change",
    "تعليق": "hold", "انتظار": "hold", "ساعه": "hours", "ساعات": "hours", "منشئ": "creator", "انشا": "creator",
    "عمل": "creator", "طلب": "request", "صلاحيه": "role roles", "صلاحيات": "role roles tools", "دور": "role",
    "محاسب": "accountant", "مدير": "admin", "مشاهد": "viewer", "مخاطر": "risk score", "خطوره": "risk",
    "مساعد": "assistant", "ينفذ": "execute", "تنفيذ": "execute", "انتهاء": "expiry", "صلاحيه_انتهاء": "expiry",
    "تاكيد": "confirmation confirm", "بوابه": "gateway", "رفض": "block", "حظر": "block", "مهله": "timeout",
}
K1, B = 1.5, 0.75


@dataclass(frozen=True)
class Chunk:
    source: str  # file name under policies/
    ref: str  # rule id (PAY-001) or the setting's path (approvals > two_approver_threshold_egp)
    text: str


def normalize(word: str) -> str:
    word = unicodedata.normalize("NFKC", word).translate(DIGITS).translate(FOLDS).lower()
    word = "".join(c for c in word if c != "ـ" and unicodedata.category(c) != "Mn")
    if re.match(r"[؀-ۿ]", word):
        for prefix in ("وال", "بال", "فال", "كال", "لل", "ال"):
            if word.startswith(prefix) and len(word) - len(prefix) >= 2:
                word = word[len(prefix):]
                break
        if word.startswith("و") and len(word) > 3:
            word = word[1:]
    elif len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return word


def tokens(text: str, *, expand: bool = False) -> list[str]:
    words = [normalize(w) for w in re.findall(r"[^\W_]+", text.replace("_", " "))]
    out = [w for w in words if w and w not in STOP]
    if expand:
        out += [normalize(e) for w in list(out) for e in GLOSSARY.get(w, "").split()]
    return out


def _chunks_from(path: Path) -> list[Chunk]:
    import yaml

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: list[Chunk] = []

    def walk(node, trail: list[str]) -> None:
        if isinstance(node, dict) and "id" in node:  # a rule: keep it whole
            body = ", ".join(f"{k}={v}" for k, v in node.items() if k != "id")
            out.append(Chunk(path.name, str(node["id"]), f"{node['id']}: {body}"))
        elif isinstance(node, dict):
            for k, v in node.items():
                walk(v, trail + [str(k)])
        elif isinstance(node, list) and all(not isinstance(v, (dict, list)) for v in node):
            where = " > ".join(trail)
            out.append(Chunk(path.name, where, f"{where}: {', '.join(map(str, node))}"))
        elif isinstance(node, list):
            for v in node:
                walk(v, trail)
        elif trail and trail[-1] != "version":
            where = " > ".join(trail)
            out.append(Chunk(path.name, where, f"{where}: {node}"))

    walk(data, [])
    return out


@lru_cache(maxsize=8)
def _index(paths: tuple[Path, ...], stamp: tuple[float, ...]) -> tuple[list[Chunk], list[Counter], dict[str, float]]:
    chunks = [c for p in paths for c in _chunks_from(p)]
    bags = [Counter(tokens(c.text + " " + c.ref)) for c in chunks]
    n = len(bags) or 1
    df = Counter(w for bag in bags for w in bag)
    idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}
    return chunks, bags, idf


def policy_files() -> list[Path]:
    import os

    one = os.getenv("POLICIES_FILE")
    if one:
        return [Path(one)]
    folder = Path(os.getenv("POLICIES_DIR") or Path(__file__).resolve().parents[3] / "policies")
    return sorted(folder.glob("*.yaml")) + sorted(folder.glob("*.yml"))


def search(query: str, top: int = 3) -> list[dict]:
    """The best-matching policy chunks, each {source, ref, text, score}; empty when nothing matches."""
    paths = tuple(p for p in policy_files() if p.exists())
    if not paths:
        return []
    chunks, bags, idf = _index(paths, tuple(p.stat().st_mtime for p in paths))
    words = tokens(query, expand=True)
    avg = sum(sum(b.values()) for b in bags) / (len(bags) or 1)
    scored = []
    for chunk, bag in zip(chunks, bags, strict=True):
        length = sum(bag.values())
        s = sum(idf.get(w, 0) * bag[w] * (K1 + 1) / (bag[w] + K1 * (1 - B + B * length / avg))
                for w in set(words) if w in bag)
        if s > 0:
            scored.append((s, chunk))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [{"source": c.source, "ref": c.ref, "text": c.text, "score": round(s, 2)} for s, c in scored[:top]]
