"""Small text helpers shared by the safety rules.

Indian scripts need some care:
- the same word can be typed with different Unicode forms, so everything is
  NFC-normalised and the invisible joiner characters are removed;
- Python's regex \\b doesn't treat Devanagari vowel signs as part of a word,
  so "लाल दवा" wouldn't match with \\b. find_term() checks word edges itself.
"""
import re
import unicodedata

JOINERS = dict.fromkeys(map(ord, "‌‍﻿"), None)

# Devanagari, Telugu and Tamil digits -> 0-9
DIGITS = {}
for start in (0x0966, 0x0C66, 0x0BE6):
    for i in range(10):
        DIGITS[start + i] = str(i)


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = text.translate(JOINERS).translate(DIGITS)
    return " ".join(text.lower().split())


def _is_word_char(ch: str) -> bool:
    # letters (L*), vowel signs and other marks (M*), and digits
    return unicodedata.category(ch)[0] in "LMN"


def find_term(text: str, term: str) -> bool:
    """True if `term` appears in `text` as a whole word (both already normalised)."""
    if not term:
        return False
    start = 0
    while (i := text.find(term, start)) != -1:
        before = text[i - 1] if i > 0 else " "
        after = text[i + len(term)] if i + len(term) < len(text) else " "
        if not _is_word_char(before) and not _is_word_char(after):
            return True
        start = i + 1
    return False


def any_term(text: str, terms) -> str | None:
    """The first term found, or None."""
    for t in terms:
        if find_term(text, t):
            return t
    return None


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[str]:
    """Every number in the text, as a plain string: "₹4,850" -> "4850",
    "2026-12-01" -> "2026", "12", "01" -> "2026", "12", "1"."""
    out = []
    for m in NUMBER.finditer(normalise(text)):
        n = m.group().replace(",", "").rstrip(".")
        out.append(canon(n))
    return out


def canon(n: str) -> str:
    """"01" and "1" and "1.0" are the same number."""
    try:
        f = float(n)
    except ValueError:
        return n
    return str(int(f)) if f == int(f) else str(f)
