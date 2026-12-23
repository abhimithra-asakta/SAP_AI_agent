"""Local sentence embeddings (BAAI/bge-small-en-v1.5): nothing leaves this machine.

The model is downloaded once (about 130 MB) into the Hugging Face cache, then loaded lazily.
Vectors are normalised, so cosine similarity is a dot product.
"""
from functools import lru_cache

import numpy as np

from . import config

# bge models expect this prefix on queries (not on the documents being searched).
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer   # heavy import, only when needed
    return SentenceTransformer(config.EMBED_MODEL, device="cpu")


def embed_documents(texts: list[str]) -> np.ndarray:
    return _model().encode(texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False)


def embed_query(text: str) -> np.ndarray:
    return _model().encode([QUERY_PREFIX + text], normalize_embeddings=True)[0]
