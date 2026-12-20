"""
backend/embedder.py

Singleton sentence-transformer for query encoding.
Loaded lazily on first call; subsequent calls are ~1 µs (cached).
"""

from __future__ import annotations

import asyncio
from functools import lru_cache

MODEL_NAME = "all-MiniLM-L6-v2"


@lru_cache(maxsize=1)
def _get_model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(MODEL_NAME)


def _encode_sync(text: str) -> list[float]:
    model = _get_model()
    vec = model.encode(text, normalize_embeddings=True)
    return vec.tolist()


async def encode(text: str) -> list[float]:
    """Encode *text* on the default executor (avoids blocking the event loop)."""
    return await asyncio.get_event_loop().run_in_executor(None, _encode_sync, text)


def vec_literal(floats: list[float]) -> str:
    """Format a list of floats as a pgvector literal '[0.1,0.2,…]'."""
    return "[" + ",".join(f"{v:.6f}" for v in floats) + "]"
