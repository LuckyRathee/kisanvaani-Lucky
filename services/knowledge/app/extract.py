"""Reads the knowledge documents into plain text, page by page.

Three kinds of trouble in the data pack (see DATA_QUALITY.md):
- the Hindi and Marathi PDFs have a broken text layer: copying the text gives
  control characters and jumbled letters, so we read the page image with OCR;
- the 2025 drip circular is a scanned image with no text at all: OCR;
- everything else (English PDFs, Word files, Markdown) reads fine as text.

Each page says how it was read ("text" or "ocr"), so a wrong answer can be
traced back to a bad OCR page.
"""
import re
import unicodedata
from collections import Counter
from pathlib import Path

import docx
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
import pypdf
import pypdfium2
import pytesseract

# English first: with hin first, tesseract reads the digit 1 as 4 ("15 जून" became "45 जून")
OCR_LANGS = {"en": "eng", "hi": "eng+hin", "mr": "eng+mar", "te": "eng+tel", "ta": "eng+tam"}
# No one resolution reads everything: in the Hindi guide 300 dpi turned "Tebucarb"
# into "1090८०४४४" and 400 dpi did the same to "Endovane" on the next page.
# So each page is tried at both and we keep the reading that checks out.
OCR_DPIS = (300, 400)
NUMBER = re.compile(r"(?<![^\s(])\d+(?:\.\d+)?(?=[\s%,.)]|$)")    # a number standing on its own


def looks_garbled(text: str) -> bool:
    """True if a PDF's text layer can't be trusted: almost empty, or full of
    control characters (what the broken Hindi/Marathi PDFs give)."""
    t = (text or "").strip()
    if len(t) < 40:
        return True
    control = sum(1 for ch in t if unicodedata.category(ch) == "Cc" and ch not in "\n\r\t")
    return control / len(t) > 0.002


def clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cc" or ch == "\n")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def ocr_page(path: Path, index: int, lang: str, dpi: int) -> str:
    image = pypdfium2.PdfDocument(path)[index].render(scale=dpi / 72).to_pil()
    return pytesseract.image_to_string(image, lang=OCR_LANGS.get(lang, "eng"))


def check_ocr(ocr: str, layer: str) -> list[str]:
    """The broken Hindi/Marathi text layer still has the right digits and the
    English product names; only the Devanagari is scrambled. So anything there
    that OCR didn't find means OCR misread it."""
    problems = []
    # counted, not just present: a misread "10" must not pass because another 10 is on the page
    missing = Counter(NUMBER.findall(layer)) - Counter(NUMBER.findall(ocr))
    if missing:
        problems.append("numbers not found by OCR: " + ", ".join(sorted(missing.elements(), key=float)))
    words = set(re.findall(r"[A-Z][a-z]{3,}", layer)) - set(re.findall(r"[A-Z][a-z]{3,}", ocr))
    if words:
        problems.append("names not found by OCR: " + ", ".join(sorted(words)))
    return problems


def read_pdf(path: Path, lang: str, scanned: bool) -> list[dict]:
    pages = []
    for i, page in enumerate(pypdf.PdfReader(path).pages):
        text = page.extract_text() or ""
        if scanned:
            pages.append({"page": i + 1, "text": clean(ocr_page(path, i, lang, OCR_DPIS[-1])),
                          "method": "ocr", "problems": []})
        elif looks_garbled(text):
            tries = []
            for dpi in OCR_DPIS:
                ocr = clean(ocr_page(path, i, lang, dpi))
                tries.append({"page": i + 1, "text": ocr, "method": "ocr", "dpi": dpi,
                              "problems": check_ocr(ocr, clean(text))})
                if not tries[-1]["problems"]:
                    break
            pages.append(min(tries, key=lambda t: len(t["problems"])))
        else:
            pages.append({"page": i + 1, "text": clean(text), "method": "text"})
    return pages


def read_docx(path: Path) -> list[dict]:
    """Paragraphs and tables in the order they appear, so a table stays under
    its heading (the order status table belongs to "3. Order status")."""
    d = docx.Document(path)
    lines = []
    for block in d.element.body.iterchildren():
        if block.tag == qn("w:p"):
            lines.append(Paragraph(block, d).text)
        elif block.tag == qn("w:tbl"):
            for r in Table(block, d).rows:
                lines.append(" | ".join(c.text.strip() for c in r.cells))
    return [{"page": 1, "text": clean("\n".join(lines)), "method": "text"}]


def read_markdown(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)      # drop the front matter
    return [{"page": 1, "text": clean(text), "method": "text"}]


def read_document(path: Path, fmt: str, lang: str) -> list[dict]:
    """fmt and lang come from the data pack's manifest.csv."""
    if fmt in ("pdf", "scanned_pdf"):
        return read_pdf(path, lang, scanned=(fmt == "scanned_pdf"))
    if fmt == "docx":
        return read_docx(path)
    if fmt == "md":
        return read_markdown(path)
    raise ValueError(f"don't know how to read {fmt}")
