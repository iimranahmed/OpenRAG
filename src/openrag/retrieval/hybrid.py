"""Queries several chunk stores in parallel and fuses their rankings."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from openrag.core.interfaces import ChunkStore
from openrag.core.models import Principal, ScoredChunk
from openrag.retrieval.fusion import reciprocal_rank_fusion


class HybridRetriever:
    def __init__(self, stores: Sequence[ChunkStore], candidates_per_store: int = 50) -> None:
        self.stores = list(stores)
        self.candidates = candidates_per_store

    async def search(self, query: str, principal: Principal, top_k: int) -> list[ScoredChunk]:
        if not self.stores:
            return []
        if len(self.stores) == 1:
            return await self.stores[0].search(query, principal, top_k)
        per_store = max(self.candidates, top_k)
        results = await asyncio.gather(
            *(s.search(query, principal, per_store) for s in self.stores)
        )
        return reciprocal_rank_fusion(results, top_k=top_k)
