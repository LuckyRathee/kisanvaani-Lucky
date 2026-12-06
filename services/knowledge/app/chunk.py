"""Cuts a document into chunks for search.

A chunk is one section (from a heading to the next), so an answer can cite
the section and the dose stays next to the pest it's for. Sections can run
over a page break (the soybean guide's girdle beetle section does); a chunk
keeps the page it starts on. Tiny sections join the one before; long ones are
split at a line break.
"""
import re

MD_HEADING = re.compile(r"^\s*#{1,6}\s+\S")
NUMBERED = re.compile(r"^\s*\d{1,2}\.\s+\S")
MAX_CHARS = 900
MIN_CHARS = 80        # only a stray line joins the section before; short sections search fine


def is_heading(line: str) -> bool:
    if MD_HEADING.match(line):
        return True
    # "5. छिड़काव के नियम" is a heading; "1. रोगी पौधों को ... नष्ट करें।" is a step
    s = line.strip()
    return bool(NUMBERED.match(s)) and len(s) < 80 and not s.endswith((".", "।", ":", ","))


def sections(pages: list[dict]):
    heading, lines, start = "", [], pages[0]["page"] if pages else 1
    for page in pages:
        for line in page["text"].splitlines():
            if is_heading(line):
                if lines:
                    yield heading, "\n".join(lines), start
                heading, lines, start = line.strip("# ").strip(), [], page["page"]
            if line.strip():
                if not lines:
                    start = page["page"]
                lines.append(line.strip())
    if lines:
        yield heading, "\n".join(lines), start


def split_long(body: str) -> list[str]:
    parts = []
    while len(body) > MAX_CHARS:
        cut = body.rfind("\n", 0, MAX_CHARS)
        cut = cut if cut > MAX_CHARS // 2 else MAX_CHARS
        parts.append(body[:cut].strip())
        body = body[cut:].strip()
    return parts + [body] if body else parts


def chunk(pages: list[dict]) -> list[dict]:
    """pages as read_document gives them; returns heading, text and page."""
    chunks = []
    for heading, body, page in sections(pages):
        if chunks and len(body) < MIN_CHARS and len(chunks[-1]["text"]) + len(body) < MAX_CHARS:
            chunks[-1]["text"] += "\n" + body            # a short section joins the one before
            continue
        for part in split_long(body):
            chunks.append({"heading": heading, "text": part, "page": page})
    return chunks
