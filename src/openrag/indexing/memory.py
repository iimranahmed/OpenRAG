"""In-memory BM25 keyword store for development and tests. Not for production use."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

from openrag.core.models import (
    Chunk,
    DocumentSelector,
    Principal,
    ScoredChunk,
    in_sources,
    matches,
)

_TOKEN = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


class InMemoryKeywordStore:
    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self._chunks: dict[str, Chunk] = {}
        self._tf: dict[str, Counter[str]] = {}

    async def upsert(self, chunks: Sequence[Chunk]) -> None:
        for c in chunks:
            self._chunks[c.id] = c
            self._tf[c.id] = Counter(tokenize(c.content))

    async def document_chunks(self, document_id: str, principal: Principal) -> list[Chunk]:
        return sorted(
            (
                c
                for c in self._chunks.values()
                if c.document_id == document_id and c.acl.allows(principal)
            ),
            key=lambda c: (c.position, c.id),
        )

    async def delete_document(self, document_id: str) -> None:
        for cid in [cid for cid, c in self._chunks.items() if c.document_id == document_id]:
            del self._chunks[cid], self._tf[cid]

    async def delete_matching(self, selector: DocumentSelector) -> None:
        for cid in [cid for cid, c in self._chunks.items() if matches(c, selector)]:
            del self._chunks[cid], self._tf[cid]

    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        # ACL pre-filter: never score content the principal cannot see.
        visible = [
            cid
            for cid, c in self._chunks.items()
            if c.acl.allows(principal) and in_sources(c, sources)
        ]
        if not visible:
            return []
        n = len(visible)
        avg_len = sum(sum(self._tf[cid].values()) for cid in visible) / n
        terms = tokenize(query)
        df = {t: sum(1 for cid in visible if t in self._tf[cid]) for t in set(terms)}
        results: list[ScoredChunk] = []
        for cid in visible:
            tf, length = self._tf[cid], sum(self._tf[cid].values())
            score = 0.0
            for t in terms:
                if not tf[t]:
                    continue
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                denom = tf[t] + self.k1 * (1 - self.b + self.b * length / avg_len)
                score += idf * tf[t] * (self.k1 + 1) / denom
            if score > 0:
                results.append(ScoredChunk(chunk=self._chunks[cid], score=score, retriever="bm25"))
        results.sort(key=lambda r: r.score, reverse=True)
        return results[:top_k]

    def __len__(self) -> int:
        return len(self._chunks)
