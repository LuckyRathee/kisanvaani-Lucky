"""Farmers' own words for pests, diseases and crops, from the data pack's
glossary.csv. "gulabi sundi" is pink bollworm, புகையான் is brown planthopper.

The words found in a question are added to it as English hints before routing,
so the router picks the right agent and the agents search the guides with the
right English name. Plain string matching, no model: it can't invent a meaning.
"""
import re

# chemical rows map slang to product names (लाल दवा is a banned product): the
# safety check deals with those, and the agents must never repeat the name
SKIP = {"chemical"}


def _has(text: str, word: str) -> bool:
    if not word:
        return False
    if word.isascii():
        # romanised words: whole words only, so "dap" doesn't match "adapt"
        return re.search(rf"(?<![a-z]){re.escape(word.lower())}(?![a-z])", text.lower()) is not None
    return word in text


def hints(question: str, rows: list[dict]) -> list[str]:
    """'गुलाबी सुंडी = pink bollworm' for each glossary term in the question.
    A longer term wins over a shorter one inside it (गुलाबी सुंडी, not सुंडी)."""
    found = []
    for r in sorted(rows, key=lambda r: -len(r["term"])):
        if r.get("category") in SKIP or r["english"].lower() in question.lower():
            continue
        for word in (r["term"], r.get("romanised")):
            if _has(question, word) and not any(word in f for f, _ in found):
                found.append((word, r["english"]))
                break
    return [f"{w} = {e}" for w, e in found]


def with_hints(question: str, rows: list[dict]) -> str:
    h = hints(question, rows)
    return question + ("\n(Local words: " + "; ".join(h) + ")" if h else "")
