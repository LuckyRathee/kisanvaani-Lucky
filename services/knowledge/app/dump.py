"""Prints what we read from each document, for checking by eye:
    python -m app.dump /data-pack [doc_id]"""
import sys
from pathlib import Path

from app.chunk import chunk
from app.extract import read_document
from app.manifest import read_manifest

data = Path(sys.argv[1])
only = sys.argv[2] if len(sys.argv) > 2 else None
for doc in read_manifest(data):
    if only and doc["doc_id"] != only:
        continue
    pages = read_document(data / doc["path"], doc["format"], doc["language"])
    chunks = chunk(pages)
    print(f"== {doc['doc_id']} ({doc['format']}, {doc['language']}): "
          f"{len(pages)} pages, {[p['method'] for p in pages]}, {len(chunks)} chunks, "
          f"{sum(len(p['text']) for p in pages)} chars")
    for p in pages:
        for problem in p.get("problems", []):
            print(f"   page {p['page']}: {problem}")
    if only:
        for p in pages:
            print(f"--- page {p['page']} ({p['method']}, {p.get('dpi', '-')} dpi)\n{p['text']}")
        for c in chunks:
            print(f"### chunk p{c['page']} [{c['heading']}] {c['text'].splitlines()[0][:70]}")
