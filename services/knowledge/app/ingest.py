"""Reads every document in the manifest, chunks it, embeds the chunks and
stores them in doc_chunks. Runs once at startup (knowledge-ingest container)
as the database owner, then exits.

A document is redone only if its file, the embedding model or the reading
code changed; otherwise its chunks are kept. Bump PIPELINE when extract.py or
chunk.py changes in a way that changes the text.

    python -m app.ingest
"""
import hashlib
import logging
import os
from pathlib import Path

import psycopg

from app.chunk import chunk
from app.embed import MODEL, as_pgvector, embed
from app.extract import read_document
from app.manifest import read_manifest

PIPELINE = "4"          # 3: short sections kept apart; 4: Word tables stay in place
DATA = Path(os.environ.get("DATA_DIR", "/data"))
log = logging.getLogger("ingest")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")


def content_hash(path: Path) -> str:
    h = hashlib.sha256(path.read_bytes())
    h.update(f"|{MODEL}|{PIPELINE}".encode())
    return h.hexdigest()[:16]


def split(value: str) -> list[str]:
    return [v.strip() for v in (value or "").split("|") if v.strip()] or ["ALL"]


def ingest(conn) -> None:
    docs = read_manifest(DATA)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM doc_chunks WHERE doc_id <> ALL(%s)", ([d["doc_id"] for d in docs],))
        for d in docs:
            path = DATA / d["path"]
            h = content_hash(path)
            cur.execute("SELECT DISTINCT content_hash FROM doc_chunks WHERE doc_id = %s", (d["doc_id"],))
            if [r[0] for r in cur.fetchall()] == [h]:
                log.info("%s unchanged", d["doc_id"])
                continue
            pages = read_document(path, d["format"], d["language"])
            for p in pages:
                for problem in p.get("problems", []):
                    log.warning("%s page %s: %s", d["doc_id"], p["page"], problem)
            chunks = chunk(pages)
            # the title and section go into the embedded text, so "soybean rust"
            # finds the rust section of the soybean guide
            vectors = embed([f"{d['title']}\n{c['heading']}\n{c['text']}" for c in chunks])
            method = {p["page"]: p["method"] for p in pages}
            cur.execute("DELETE FROM doc_chunks WHERE doc_id = %s", (d["doc_id"],))
            for n, (c, v) in enumerate(zip(chunks, vectors)):
                cur.execute(
                    "INSERT INTO doc_chunks (doc_id, chunk_no, path, title, version, effective_from, superseded_by, "
                    "language, domains, states, crop, page, heading, text, method, content_hash, embedding) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)",
                    (d["doc_id"], n, d["path"], d["title"], int(d["version"] or 0), d["effective_from"] or None,
                     d["superseded_by"] or None, d["language"], split(d["domain"]), split(d["state"]),
                     d["crop"] or None, c["page"], c["heading"] or None, c["text"], method[c["page"]], h,
                     as_pgvector(v)))
            log.info("%s: %d chunks (%s)", d["doc_id"], len(chunks), ", ".join(sorted(set(method.values()))))
    conn.commit()


if __name__ == "__main__":
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        ingest(conn)
