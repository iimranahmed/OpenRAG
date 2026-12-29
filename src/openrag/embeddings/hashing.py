"""Deterministic feature-hashing embedder for tests and offline development.

It captures word overlap, not meaning. Use a real model for anything beyond local
development.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Sequence

from openrag.indexing.memory import tokenize


class HashEmbedder:
    identity = "hash"

    def __init__(self, dimensions: int = 256) -> None:
        self.dimensions = dimensions

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        for token in tokenize(text):
            digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        # pgvector cosine distance is undefined for a zero vector, so keep it non-zero.
        if norm == 0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]
