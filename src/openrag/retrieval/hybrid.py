"""Queries several searchers in parallel and fuses their rankings."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from openrag.core.interfaces import Searcher
from openrag.core.models import Principal, ScoredChunk
from openrag.retrieval.fusion import reciprocal_rank_fusion


class HybridRetriever:
    def __init__(self, searchers: Sequence[Searcher], candidates_per_store: int = 50) -> None:
        self.searchers = list(searchers)
        self.candidates = candidates_per_store

    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        if not self.searchers:
            return []
        if len(self.searchers) == 1:
            return await self.searchers[0].search(query, principal, top_k, sources)
        per_store = max(self.candidates, top_k)
        results = await asyncio.gather(
            *(s.search(query, principal, per_store, sources) for s in self.searchers)
        )
        return reciprocal_rank_fusion(results, top_k=top_k)
