"""In-memory brute-force vector store for development and tests. Not for production use."""

from __future__ import annotations

from collections.abc import Sequence

from openrag.core.interfaces import Embedder
from openrag.core.models import (
    Chunk,
    DocumentSelector,
    Principal,
    ScoredChunk,
    in_sources,
    matches,
)


class InMemoryVectorStore:
    def __init__(self, embedder: Embedder) -> None:
        self.embedder = embedder
        self._chunks: dict[str, Chunk] = {}

    async def upsert(self, chunks: Sequence[Chunk]) -> None:
        if not chunks:
            return
        vectors = await self.embedder.embed([c.content for c in chunks])
        for c, v in zip(chunks, vectors, strict=True):
            self._chunks[c.id] = c.model_copy(update={"embedding": v})

    async def document_chunks(self, document_id: str, principal: Principal) -> list[Chunk]:
        chunks = sorted(
            (
                c
                for c in self._chunks.values()
                if c.document_id == document_id and c.acl.allows(principal)
            ),
            key=lambda c: (c.position, c.id),
        )
        # Vectors are not returned to callers (same as search).
        return [c.model_copy(update={"embedding": None}) for c in chunks]

    async def delete_document(self, document_id: str) -> None:
        for cid in [cid for cid, c in self._chunks.items() if c.document_id == document_id]:
            del self._chunks[cid]

    async def delete_matching(self, selector: DocumentSelector) -> None:
        for cid in [cid for cid, c in self._chunks.items() if matches(c, selector)]:
            del self._chunks[cid]

    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        [q] = await self.embedder.embed([query])
        results = [
            ScoredChunk(
                chunk=c.model_copy(update={"embedding": None}),
                score=_cosine(q, c.embedding or []),
                retriever="vector",
            )
            for c in self._chunks.values()
            if c.acl.allows(principal) and in_sources(c, sources)
        ]
        results.sort(key=lambda r: r.score, reverse=True)
        return results[:top_k]

    def __len__(self) -> int:
        return len(self._chunks)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0
