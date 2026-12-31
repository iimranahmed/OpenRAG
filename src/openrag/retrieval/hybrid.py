"""Queries several searchers in parallel and fuses their rankings."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from openrag.core.interfaces import Reranker, Searcher
from openrag.core.models import Principal, ScoredChunk
from openrag.retrieval.fusion import reciprocal_rank_fusion


class HybridRetriever:
    def __init__(
        self,
        searchers: Sequence[Searcher],
        candidates_per_store: int = 50,
        reranker: Reranker | None = None,
        rerank_top_k: int = 8,
    ) -> None:
        self.searchers = list(searchers)
        self.candidates = candidates_per_store
        # Optional cross-encoder reranker after fusion (spec 009, #10). It only sees the
        # permission-filtered candidates and can only reorder them.
        self.reranker = reranker
        self.rerank_top_k = rerank_top_k

    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        if not self.searchers:
            return []
        # With a reranker, fuse the whole candidate pool and cut after reranking, so a
        # passage ranked below top_k can still be promoted (review of #39). Without one,
        # cut at the caller's top_k as before.
        limit = max(self.candidates, top_k) if self.reranker is not None else top_k
        if len(self.searchers) == 1:
            fused = await self.searchers[0].search(query, principal, limit, sources)
        else:
            per_store = max(self.candidates, limit)
            results = await asyncio.gather(
                *(s.search(query, principal, per_store, sources) for s in self.searchers)
            )
            fused = reciprocal_rank_fusion(results, top_k=limit)
        if self.reranker is None:
            return fused
        if not fused:
            return []
        # The result count is capped at rerank_top_k (documented on SearchRequest.top_k).
        return await self.reranker.rerank(query, fused, min(self.rerank_top_k, len(fused)))
