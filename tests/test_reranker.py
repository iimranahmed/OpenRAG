"""Reranker adapter tests (spec 009, #10): request shape, ordering, errors, no network."""

from __future__ import annotations

import json

import httpx
import pytest

from openrag.core.models import ACL, Chunk, ScoredChunk
from openrag.retrieval.reranker import OpenAICompatibleReranker, RerankError


def _hits(n: int) -> list[ScoredChunk]:
    return [
        ScoredChunk(
            chunk=Chunk(
                id=f"c{i}",
                document_id=f"d{i}",
                content=f"passage {i}",
                position=0,
                acl=ACL(public=True),
            ),
            score=1.0 / (i + 1),
            retriever="rrf",
        )
        for i in range(n)
    ]


def _client(
    calls: list[dict[str, object]],
    results: list[dict[str, object]] | None = None,
    status: int = 200,
    body: object | None = None,
) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        if body is not None:
            return httpx.Response(status, json=body)
        payload = results if results is not None else []
        return httpx.Response(status, json={"results": payload})

    return httpx.AsyncClient(base_url="https://x/v1", transport=httpx.MockTransport(handler))


async def test_rerank_sends_the_query_documents_and_top_n() -> None:
    calls: list[dict[str, object]] = []
    r = OpenAICompatibleReranker(
        "rerank-m", client=_client(calls, results=[{"index": 0, "relevance_score": 0.5}])
    )
    await r.rerank("what is the retry policy", _hits(3), 2)
    assert calls[0]["model"] == "rerank-m"
    assert calls[0]["query"] == "what is the retry policy"
    assert calls[0]["documents"] == ["passage 0", "passage 1", "passage 2"]
    assert calls[0]["top_n"] == 2


async def test_rerank_orders_by_score_and_caps_at_top_k() -> None:
    # The reranker puts the last candidate first: index 2, then 0, then 1.
    results = [
        {"index": 2, "relevance_score": 0.9},
        {"index": 0, "relevance_score": 0.5},
        {"index": 1, "relevance_score": 0.1},
    ]
    r = OpenAICompatibleReranker("rerank-m", client=_client([], results=results))
    out = await r.rerank("q", _hits(3), 2)
    assert [h.chunk.id for h in out] == ["c2", "c0"]
    assert all(h.retriever == "rerank" for h in out)
    assert out[0].score == pytest.approx(0.9)


async def test_rerank_ignores_unknown_indices() -> None:
    results = [
        {"index": 9, "relevance_score": 0.99},  # not a candidate
        {"index": 1, "relevance_score": 0.4},
    ]
    r = OpenAICompatibleReranker("rerank-m", client=_client([], results=results))
    out = await r.rerank("q", _hits(2), 5)
    assert [h.chunk.id for h in out] == ["c1"]


async def test_rerank_returns_fewer_results_as_is() -> None:
    results = [{"index": 0, "relevance_score": 0.3}]
    r = OpenAICompatibleReranker("rerank-m", client=_client([], results=results))
    out = await r.rerank("q", _hits(3), 8)
    assert [h.chunk.id for h in out] == ["c0"]


async def test_rerank_non_2xx_raises_rerank_error() -> None:
    r = OpenAICompatibleReranker("rerank-m", client=_client([], status=503, body={"error": "busy"}))
    with pytest.raises(RerankError, match="rerank"):
        await r.rerank("q", _hits(2), 2)


async def test_rerank_malformed_reply_raises_rerank_error() -> None:
    r = OpenAICompatibleReranker("rerank-m", client=_client([], status=200, body={"nope": True}))
    with pytest.raises(RerankError, match="rerank"):
        await r.rerank("q", _hits(2), 2)


async def test_rerank_empty_candidates_makes_no_request() -> None:
    calls: list[dict[str, object]] = []
    r = OpenAICompatibleReranker("rerank-m", client=_client(calls, results=[]))
    assert await r.rerank("q", [], 5) == []
    assert calls == []


async def test_rerank_network_error_raises_rerank_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host", request=request)

    client = httpx.AsyncClient(base_url="https://x/v1", transport=httpx.MockTransport(handler))
    r = OpenAICompatibleReranker("rerank-m", client=client)
    with pytest.raises(RerankError, match="rerank"):
        await r.rerank("q", _hits(1), 1)


# --- Review of #39: bad replies are errors; duplicates are dropped ------------------------


async def test_empty_results_list_is_a_rerank_error() -> None:
    """An empty results list is a bad reply, not 'no results' (review of #39, item 3)."""
    r = OpenAICompatibleReranker("rerank-m", client=_client([], results=[]))
    with pytest.raises(RerankError, match="no usable results"):
        await r.rerank("q", _hits(3), 2)


async def test_only_unknown_indices_is_a_rerank_error() -> None:
    r = OpenAICompatibleReranker(
        "rerank-m", client=_client([], results=[{"index": 9, "relevance_score": 0.9}])
    )
    with pytest.raises(RerankError, match="no usable results"):
        await r.rerank("q", _hits(2), 2)


async def test_repeated_index_returns_the_chunk_once() -> None:
    results = [
        {"index": 1, "relevance_score": 0.9},
        {"index": 1, "relevance_score": 0.8},
        {"index": 0, "relevance_score": 0.2},
    ]
    r = OpenAICompatibleReranker("rerank-m", client=_client([], results=results))
    out = await r.rerank("q", _hits(3), 5)
    assert [h.chunk.id for h in out] == ["c1", "c0"]


# --- Review of #39 (second round): a rejected or missing key names the variable ----------


async def test_rejected_key_names_the_variable_to_set() -> None:
    """A 401 must say which API-key variable to set, not just 'try again'."""
    r = OpenAICompatibleReranker(
        "rerank-m",
        client=_client([], status=401, body={"error": "invalid"}),
        api_key="not-the-right-key",
        api_key_env="RERANK_API_KEY",
    )
    with pytest.raises(
        RerankError,
        match=r"Reranker not configured: the provider rejected the key in RERANK_API_KEY",
    ):
        await r.rerank("q", _hits(2), 2)


async def test_missing_key_is_caught_before_sending_document_text() -> None:
    calls: list[dict[str, object]] = []
    r = OpenAICompatibleReranker("rerank-m", client=_client(calls), api_key_env="RERANK_API_KEY")
    with pytest.raises(RerankError, match=r"set RERANK_API_KEY"):
        await r.rerank("q", _hits(2), 2)
    assert calls == []  # no chunk text left the process
