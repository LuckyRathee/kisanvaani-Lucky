"""The data pack's knowledge/manifest.csv: one row per document, with its
format, language, version and what it replaces."""
import csv
from pathlib import Path


def read_manifest(data_dir: Path) -> list[dict]:
    with open(data_dir / "knowledge" / "manifest.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))
