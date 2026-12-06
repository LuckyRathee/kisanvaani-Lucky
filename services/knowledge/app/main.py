"""knowledge: searches the cooperative's documents (policies, crop guides,
scheme circulars). Connects as kv_app and only reads.

GET /search?q=...&crop=...&k=4&old=false

Returns the best matching sections, with the document title and page to
cite. Documents that have been replaced (the 2025 drip circular) are left
out. With old=true it's the other way round: only replaced documents, each
saying what replaced it. Never both at once: given the 2025 and 2026 drip
circulars together, the model gave the 2026 rates as the 2025 ones.
"""
import logging
import os
import threading

import psycopg
from fastapi import FastAPI, HTTPException, Query
from psycopg_pool import ConnectionPool

from app.embed import as_pgvector, embed, model

# Below this similarity a section isn't about the question. From
# tests/search_queries.py: off-topic questions (IPL, phones) scored at most 0.35,
# the weakest right answer 0.50 (a Marathi insurance question).
MIN_SCORE = float(os.environ.get("MIN_SCORE", "0.42"))
# Only sections close to the best one. Lower down it's near-ties between
# unrelated documents: for "DAP delivery times and complaints" the ordering
# policy scored 0.60 and a drip circular section 0.53, and the answer then
# cited the circular. What the agent reads and what gets cited are the same
# set, so it can't use a section that isn't in the source line.
MARGIN = float(os.environ.get("MARGIN", "0.06"))

log = logging.getLogger("knowledge")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=4, open=False)
app = FastAPI(title="KisanVaani knowledge search")
ready = threading.Event()


def _load():
    model()                     # first start downloads it, which takes a few minutes
    ready.set()
    log.info("embedding model loaded")


@app.on_event("startup")
def startup():
    pool.open()
    threading.Thread(target=_load, daemon=True).start()


@app.get("/health")
def health():
    if not ready.is_set():
        raise HTTPException(503, "loading the embedding model")
    return {"ok": True}


def cite(r: dict) -> str:
    """The source: the file name, as the eval and the other tools use, plus the
    page when there's more than one (soybean_guide_hi.pdf#page=2). The
    orchestrator turns it into a name to read out."""
    name = r["path"].rsplit("/", 1)[-1]
    return name + (f"#page={r['page']}" if r["pages"] > 1 else "")


@app.get("/search")
def search(q: str = Query(min_length=2, max_length=500), crop: str | None = None,
           k: int = Query(4, ge=1, le=8), old: bool = False):
    if not ready.is_set():
        raise HTTPException(503, "loading the embedding model")
    vec = as_pgvector(embed([q])[0])
    with pool.connection() as conn, conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        # crop narrows but never hides general documents (policies have no crop)
        cur.execute(
            "SELECT c.doc_id, c.title, c.path, c.page, c.heading, c.text, c.effective_from, "
            "       c.superseded_by, n.title AS replaced_by_title, n.effective_from AS replaced_from, "
            "       (SELECT max(page) FROM doc_chunks WHERE doc_id = c.doc_id) AS pages, "
            "       1 - (c.embedding <=> %(v)s::vector) AS score "
            "FROM doc_chunks c LEFT JOIN LATERAL "
            "  (SELECT title, effective_from FROM doc_chunks WHERE doc_id = c.superseded_by LIMIT 1) n ON true "
            "WHERE (c.superseded_by IS NOT NULL) = %(old)s "
            "  AND (%(crop)s::text IS NULL OR c.crop IS NULL OR c.crop = lower(%(crop)s)) "
            "ORDER BY c.embedding <=> %(v)s::vector LIMIT %(k)s",
            {"v": vec, "old": old, "crop": crop, "k": k})
        rows = cur.fetchall()
        # A question about old rules is about one short replaced document, so all
        # its matching sections come back: the 2025 circular's rate section,
        # under a garbled OCR heading, scored 0.07 below its title section.
        cut = MIN_SCORE if old or not rows else max(MIN_SCORE, rows[0]["score"] - MARGIN)
        rows = [r for r in rows if r["score"] >= cut]
    log.info("search %r crop=%s old=%s -> %s", q[:80], crop, old,
             [(r["doc_id"], r["page"], round(r["score"], 2)) for r in rows])
    if not rows:
        return {"results": [], "facts": [], "error": "no document covers this"}

    results, facts = [], []
    for r in rows:
        item = {"document": r["title"], "section": r["heading"], "text": r["text"],
                "effective_from": str(r["effective_from"])}
        if r["pages"] > 1:
            item["page"] = r["page"]
        if r["superseded_by"]:
            item["replaced_by"] = f"{r['replaced_by_title']}, in force from {r['replaced_from']}"
        results.append(item)
        value = r["title"] + (f": {r['heading']}" if r["heading"] else "")
        if r["superseded_by"]:
            value += f" (old rules, replaced by {r['replaced_by_title']})"
        facts.append({"name": "document", "value": value, "source": cite(r)})
    # one fact per document is enough for the source line
    facts = list({f["source"]: f for f in facts}.values())
    return {"results": results, "facts": facts}
