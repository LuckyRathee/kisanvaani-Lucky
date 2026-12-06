"""Banned product names are blanked out of document text before an agent reads it."""
from app.tools import redact

NAMES = sorted(["Endovane 35 EC", "Endovane", "endo", "लाल दवा", "Carbosulfex 25 EC", "Carbosulfex"], key=len, reverse=True)


def test_names_and_aliases_go():
    # the cotton guide's spraying rules list the banned products
    text = redact({"text": "Banned products in this dataset (Endovane 35 EC, Carbosulfex) must never be used."}, NAMES)["text"]
    assert "Endovane" not in text and "Carbosulfex" not in text
    assert text.count("[a product the cooperative has banned]") == 2
    assert "लाल दवा" not in redact("किसान इसे लाल दवा कहते हैं", NAMES)


def test_other_words_stay():
    assert redact("The expert must endorse it. Use Florimectin 5 SG.", NAMES) == "The expert must endorse it. Use Florimectin 5 SG."
