"""Turns text into vectors with bge-m3, run locally on the CPU.

bge-m3 because the questions come in Hindi, Marathi, Telugu, Tamil and
English and most documents are in English: a Hindi question has to find an
English paragraph. It's about 2.3 GB, downloaded on first start into the
"models" volume (HF_HOME), so the image itself stays small.
"""
import os

MODEL = os.environ.get("EMBED_MODEL", "BAAI/bge-m3")
DIM = 1024
_model = None


def model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer     # slow import, only when needed
        _model = SentenceTransformer(MODEL, device="cpu")
    return _model


def embed(texts: list[str]) -> list[list[float]]:
    return model().encode(texts, normalize_embeddings=True, batch_size=8).tolist()


def as_pgvector(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"
