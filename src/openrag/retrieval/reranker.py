"""Cross-encoder reranker for an OpenAI-compatible /rerank endpoint (spec 009, #10).

Sits after RRF fusion: takes the fused, permission-filtered candidates and returns a
reordered subset by relevance score. The reranker can only reorder the chunks it is
given (it returns indices into them), so it is never a path to content the caller
cannot see (Principle I — the filter stays in the store query, ADR 0002).
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import httpx

from openrag.core.config import RerankerConfig
from openrag.core.models import ScoredChunk


class RerankError(Exception):
    """The reranker endpoint failed; the message is safe to show an operator."""


class OpenAICompatibleReranker:
    def __init__(
        self,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        api_key: str = "",
        client: httpx.AsyncClient | None = None,
        timeout: float = 30.0,
        api_key_env: str = "",
    ) -> None:
        self.model = model
        # The variable the key came from, so a 401 can name what to set (review of #39).
        self.api_key_env = api_key_env
        self._missing_key = bool(api_key_env) and not api_key
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout
        )

    async def rerank(
        self, query: str, chunks: Sequence[ScoredChunk], top_k: int
    ) -> list[ScoredChunk]:
        """Reorder `chunks` by the reranker's score; keep at most `top_k`."""
        if not chunks:
            return []
        if self._missing_key:  # never send document text without the configured key
            raise RerankError(
                f"Reranker not configured: set {self.api_key_env} "
                '(or set reranker.api_key_env: "" for a server that needs no key)'
            )
        body: dict[str, object] = {
            "model": self.model,
            "query": query,
            "documents": [c.chunk.content for c in chunks],
            "top_n": top_k,
        }
        try:
            response = await self._client.post("/rerank", json=body)
        except httpx.RequestError as exc:
            raise RerankError(f"Reranker '{self.model}' could not be reached: {exc}") from exc
        if response.status_code in (401, 403):
            raise RerankError(
                "Reranker not configured: the provider rejected the key"
                + (f" in {self.api_key_env}" if self.api_key_env else "")
                + f" (reranker '{self.model}')"
            )
        if response.status_code >= 400:
            raise RerankError(f"Reranker '{self.model}' failed ({response.status_code}); try again")
        try:
            results = response.json()["results"]
            scored = [(int(r["index"]), float(r["relevance_score"])) for r in results]
        except (ValueError, KeyError, TypeError) as exc:
            raise RerankError(f"Reranker '{self.model}' sent an unexpected reply") from exc
        if not isinstance(results, list):
            raise RerankError(f"Reranker '{self.model}' sent an unexpected reply")
        ranked = sorted(scored, key=lambda pair: pair[1], reverse=True)
        out: list[ScoredChunk] = []
        seen: set[int] = set()
        for index, score in ranked:
            if not 0 <= index < len(chunks) or index in seen:
                continue  # unknown index, or a repeated one: never return a chunk twice
            seen.add(index)
            out.append(ScoredChunk(chunk=chunks[index].chunk, score=score, retriever="rerank"))
            if len(out) >= top_k:
                break
        if not out:
            # A reply that yields nothing (empty list, or only unknown indices) is a bad
            # reply, not "no results" — do not silently drop every candidate (#39).
            raise RerankError(f"Reranker '{self.model}' returned no usable results")
        return out

    async def close(self) -> None:
        await self._client.aclose()


def build_reranker(config: RerankerConfig | None) -> OpenAICompatibleReranker | None:
    """The configured reranker, or None when none is configured (off by default)."""
    if config is None:
        return None
    if config.provider != "openai":
        raise ValueError(
            f"Unknown reranker provider '{config.provider}': only 'openai' "
            "(any OpenAI-compatible /rerank endpoint) is implemented"
        )
    key = os.environ.get(config.api_key_env, "") if config.api_key_env else ""
    return OpenAICompatibleReranker(
        model=config.model,
        base_url=config.base_url,
        api_key=key,
        api_key_env=config.api_key_env,
    )
