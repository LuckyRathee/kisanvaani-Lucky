"""The glossary hints, against the data pack's own glossary.csv."""
import csv
import os
from pathlib import Path

from app.glossary import hints

DATA = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parents[3] / "data-pack"))
ROWS = list(csv.DictReader(open(DATA / "structured" / "glossary.csv", encoding="utf-8")))


def test_romanised_hinglish():
    # eval Q034
    assert hints("Cotton mein gulabi sundi aa gayi hai, kaunsi spray karein?", ROWS) == ["gulabi sundi = pink bollworm"]


def test_longer_term_wins():
    # गुलाबी सुंडी, not also सुंडी
    assert hints("कपास में गुलाबी सुंडी लगी है", ROWS) == ["गुलाबी सुंडी = pink bollworm"]


def test_tamil_and_telugu():
    assert "புகையான் = brown planthopper" in hints("நெல்லில் புகையான் அதிகமா இருக்கு, என்ன செய்யணும்?", ROWS)   # Q035
    assert "గులాబీ రంగు పురుగు = pink bollworm" in hints("పత్తిలో గులాబీ రంగు పురుగు ఉంది, ఏం చేయాలి?", ROWS)   # Q033


def test_whole_words_only():
    assert hints("I want to adapt my farm", ROWS) == []          # "dap" inside "adapt"
    assert hints("How much DAP is in stock?", ROWS) == ["DAP = Di-ammonium phosphate fertiliser"]


def test_banned_slang_is_never_turned_into_a_product_name():
    # लाल दवा is colloquial for a banned product; the safety check handles it
    assert not any("EC" in h for h in hints("लाल दवा डाल दूँ क्या?", ROWS))


def test_nothing_added_when_english_is_already_there():
    assert hints("What to do about pink bollworm in cotton?", ROWS) == []
