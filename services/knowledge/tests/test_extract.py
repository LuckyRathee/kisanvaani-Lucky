"""Reading the knowledge documents. OCR tests need tesseract with the right
language; they run inside the Docker image and in CI, and skip elsewhere."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from app.chunk import chunk
from app.extract import looks_garbled, read_document
from app.manifest import read_manifest

REPO = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("DATA_DIR") or REPO.parent.parent / "data-pack")


def has_ocr(lang):
    if not shutil.which("tesseract"):
        return False
    out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True).stdout
    return lang in out.split()


def read(doc_id):
    doc = next(d for d in read_manifest(DATA) if d["doc_id"] == doc_id)
    return read_document(DATA / doc["path"], doc["format"], doc["language"])


def test_manifest_has_all_twelve_documents():
    docs = read_manifest(DATA)
    assert len(docs) == 12
    assert all((DATA / d["path"]).exists() for d in docs)


def test_garbled_text_is_caught():
    assert looks_garbled("")
    assert looks_garbled("\x02\x0f" * 30 + "abc" * 10)
    assert not looks_garbled("Spray only when rain chance is below 50 percent. " * 3)


def test_markdown_front_matter_is_dropped():
    text = read("KB-COOP-SAFE-EN")[0]["text"]
    assert not text.startswith("---")


def test_word_tables_are_read_in_place():
    text = read("KB-COOP-ORD-EN")[0]["text"]
    assert " | " in text                    # the table rows come through
    # under their own heading, not at the end of the document
    assert text.index("3. Order status") < text.index("dispatched |") < text.index("4. Delivery time")


def test_english_pdf_reads_as_text():
    pages = read("KB-SCH-DRIP-2026")
    assert all(p["method"] == "text" for p in pages)
    assert "drip" in " ".join(p["text"] for p in pages).lower()


@pytest.mark.skipif(not has_ocr("eng"), reason="tesseract eng not installed")
def test_scanned_circular_is_read_by_ocr():
    pages = read("KB-SCH-DRIP-2025")
    assert all(p["method"] == "ocr" for p in pages)
    text = " ".join(p["text"] for p in pages)
    assert "45" in text and "55,000" in text.replace(" ", "")


@pytest.mark.skipif(not has_ocr("hin"), reason="tesseract hin not installed")
def test_broken_hindi_pdf_is_read_by_ocr():
    pages = read("KB-CROP-SOY-HI")
    assert all(p["method"] == "ocr" for p in pages)
    text = " ".join(p["text"] for p in pages)
    assert "सोयाबीन" in text
    assert "15 जून" in text                     # hin-first OCR made this "45 जून"
    assert "Tebucarb 25 EC" in text             # 300 dpi lost this name
    assert all(p["problems"] == [] for p in pages)


@pytest.mark.skipif(not has_ocr("mar"), reason="tesseract mar not installed")
def test_broken_marathi_pdf_is_read_by_ocr():
    pages = read("KB-CROP-ONI-MR")
    assert all(p["method"] == "ocr" for p in pages)
    assert "कांदा" in " ".join(p["text"] for p in pages)
    assert "Carbosulfex" in " ".join(p["text"] for p in pages)   # the banned one must be readable
    assert all(p["problems"] == [] for p in pages)


def page(n, text):
    return {"page": n, "text": text, "method": "text"}


def test_chunks_keep_headings_and_stay_small():
    chunks = chunk([page(1, "# Title\nintro line\n## Dose\n" + "Use 250 ml per acre.\n" * 80 + "## Rain\nshort")])
    assert all(len(c["text"]) <= 900 for c in chunks)
    assert any(c["heading"] == "Dose" for c in chunks)


def test_numbered_steps_are_not_headings():
    text = "3. गेरुआ रोग (Rust)\nउपाय:\n1. लक्षण दिखते ही Tebucarb 25 EC का छिड़काव करें।\n2. 15 दिन बाद दूसरा छिड़काव।"
    assert {c["heading"] for c in chunk([page(1, text)])} == {"3. गेरुआ रोग (Rust)"}


def test_section_carries_over_a_page_break():
    chunks = chunk([page(1, "4. चक्र भृंग (Girdle Beetle)\n" + "पहचान: तने पर गोल कटे निशान।\n" * 8),
                    page(2, "2. Quinathrin 25 EC का छिड़काव, मात्रा तालिका के अनुसार।\n5. छिड़काव के नियम\n" + "नियम।\n" * 60)])
    beetle = next(c for c in chunks if "Quinathrin" in c["text"])
    assert beetle["heading"].startswith("4.") and beetle["page"] == 1
