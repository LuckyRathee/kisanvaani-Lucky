"""What to do with a photo the speech service has looked at.

- a dark, washed-out or blurry photo: ask for a retake, nothing else runs;
- not a crop, or the model isn't sure: an expert looks at it (ticket);
- otherwise the model's description is added to the farmer's question, the
  way glossary hints are, and the crop health agent answers from the guide.

The description comes from a model looking at a picture the farmer sent, so
it's treated like anything else typed in: only fixed fields, no numbers,
short, and it's a hint for the agent, never the answer.
"""
import re

CROPS = {"soybean", "cotton", "onion", "paddy", "wheat", "turmeric", "tomato", "chilli"}
RETAKE = {"dark": "photo_dark", "bright": "photo_bright", "blurry": "photo_blurry"}
DEFAULT_QUESTION = "What is wrong with my crop in this photo?"


def clean(text: str, words: int) -> str:
    text = re.sub(r"[^A-Za-z ,'-]", " ", str(text or ""))       # no digits, no markup, English only
    return " ".join(text.split()[:words])


def decide(check: dict) -> tuple[str, dict]:
    """('retake', {message}), ('expert', {finding}) or ('answer', {finding})."""
    if not check.get("ok"):
        return "retake", {"message": RETAKE.get(check.get("problem"), "photo_blurry"), "problem": check.get("problem")}
    f = check.get("finding") or {}
    finding = {
        "crop": f.get("crop") if f.get("crop") in CROPS else "unknown",
        "part": clean(f.get("part"), 2) or "plant",
        "symptoms": clean(f.get("symptoms"), 30),
        "looks_like": clean(f.get("looks_like"), 4),
        "confidence": f.get("confidence") if f.get("confidence") in ("high", "medium", "low") else "low",
    }
    sure = (f.get("is_crop_photo") is True and finding["confidence"] != "low"
            and finding["looks_like"].lower() not in ("", "unclear", "unknown", "healthy")
            and finding["crop"] != "unknown")
    return ("answer" if sure else "expert"), finding


NOTE_START = "(Photo of my "


def note(finding: dict) -> str:
    return (f"{NOTE_START}{finding['crop']} {finding['part']}: {finding['symptoms']}. "
            f"A model looking at the photo thinks it may be {finding['looks_like']}; "
            "check this against the crop guide's symptoms.)")


def split(text: str) -> tuple[str, str | None]:
    """A question with a photo note -> (the farmer's own words, the note).
    The farmer sees their words on their ticket; the expert sees both."""
    i = text.find(NOTE_START)
    if i < 0:
        return text, None
    words = text[:i].strip()
    return ("" if words == DEFAULT_QUESTION else words), text[i:].strip()
