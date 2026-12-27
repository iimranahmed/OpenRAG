"""Rank fusion for combining results from multiple retrievers."""

from __future__ import annotations

from collections.abc import Sequence

from openrag.core.models import ScoredChunk


def reciprocal_rank_fusion(
    result_lists: Sequence[Sequence[ScoredChunk]], k: int = 60, top_k: int | None = None
) -> list[ScoredChunk]:
    """Merge ranked lists with RRF: score(d) = sum over lists of 1 / (k + rank(d))."""
    scores: dict[str, float] = {}
    best: dict[str, ScoredChunk] = {}
    for results in result_lists:
        for rank, item in enumerate(results, start=1):
            cid = item.chunk.id
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
            best.setdefault(cid, item)
    ranked = sorted(scores, key=lambda cid: scores[cid], reverse=True)
    fused = [
        ScoredChunk(chunk=best[cid].chunk, score=scores[cid], retriever="rrf") for cid in ranked
    ]
    return fused[:top_k] if top_k else fused
