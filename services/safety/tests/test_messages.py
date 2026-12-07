"""The fixed replies: every one in every language, and the photo ones never
talk about spraying."""
import re

from app.messages import LANGS, MESSAGES

SPRAY_WORDS = ["spray", "छिड़काव", "फवार", "పిచికారీ", "தெளி"]


def test_every_message_in_every_language():
    for key, texts in MESSAGES.items():
        assert set(LANGS) <= set(texts), key


def test_photo_replies_say_retake_and_never_spray():
    for key in ("photo_dark", "photo_bright", "photo_blurry", "photo_unclear"):
        for text in MESSAGES[key].values():
            assert not any(w in text.lower() for w in SPRAY_WORDS), (key, text)
    for key, word in (("photo_dark", "light"), ("photo_blurry", "clear")):
        en = MESSAGES[key]["en"].lower()
        assert re.search(r"\bretake\b", en) and re.search(rf"\b{word}\b", en), key
