import json

import httpx
import pytest

from openrag.embeddings import HashEmbedder, OpenAICompatibleEmbedder


async def test_hash_embedder_is_deterministic_and_normalized() -> None:
    e = HashEmbedder(dimensions=64)
    [a1], [a2], [empty] = (
        await e.embed(["retry policy"]),
        await e.embed(["retry policy"]),
        await e.embed([""]),
    )
    assert a1 == a2 and len(a1) == 64
    assert abs(sum(v * v for v in a1) - 1.0) < 1e-9
    assert any(empty)  # never the zero vector


def _mock_client(calls: list[dict[str, object]], dims: int) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        data = [{"index": i, "embedding": [float(i)] * dims} for i in range(len(body["input"]))]
        return httpx.Response(200, json={"data": list(reversed(data))})

    return httpx.AsyncClient(base_url="https://x/v1", transport=httpx.MockTransport(handler))


async def test_openai_embedder_batches_and_orders() -> None:
    calls: list[dict[str, object]] = []
    e = OpenAICompatibleEmbedder("m", dimensions=3, batch_size=2, client=_mock_client(calls, 3))
    out = await e.embed(["a", "b", "c"])
    assert [c["input"] for c in calls] == [["a", "b"], ["c"]]
    assert calls[0]["dimensions"] == 3
    assert out == [[0.0] * 3, [1.0] * 3, [0.0] * 3]


async def test_openai_embedder_rejects_wrong_dimensions() -> None:
    e = OpenAICompatibleEmbedder("m", dimensions=4, client=_mock_client([], 3))
    with pytest.raises(ValueError, match="3 dimensions"):
        await e.embed(["a"])


# --- Spec 005 (#22): embedder identity


def test_embedder_identities() -> None:
    from openrag.embeddings import HashEmbedder, OpenAICompatibleEmbedder

    assert HashEmbedder(dimensions=64).identity == "hash"
    assert OpenAICompatibleEmbedder(model="m", dimensions=8).identity == "openai/m"
    assert OpenAICompatibleEmbedder(model="m", dimensions=8, provider="azure").identity == "azure/m"
    other_host = OpenAICompatibleEmbedder(
        model="m", dimensions=8, api_key="k", base_url="http://localhost:11434/v1"
    )
    assert other_host.identity == "openai/m"  # address and key don't identify the model


def test_build_embedder_passes_the_provider() -> None:
    from openrag.core.config import EmbeddingConfig
    from openrag.indexing.factory import build_embedder

    assert build_embedder(EmbeddingConfig(provider="hash")).identity == "hash"
    emb = build_embedder(
        EmbeddingConfig(provider="openai", model="text-embedding-3-small", dimensions=1536)
    )
    assert emb.identity == "openai/text-embedding-3-small"


# --- Spec 014 US1 (#32): the default embedder is the local model server


async def test_default_embedder_calls_the_local_server_keyless() -> None:
    from openrag.core.config import EmbeddingConfig
    from openrag.indexing.factory import build_embedder

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        n = len(json.loads(request.content)["input"])
        return httpx.Response(
            200, json={"data": [{"index": i, "embedding": [0.5] * 768} for i in range(n)]}
        )

    emb = build_embedder(EmbeddingConfig(), transport=httpx.MockTransport(handler))
    assert emb.identity == "openai/nomic-embed-text"
    assert len((await emb.embed(["hello"]))[0]) == 768
    [request] = seen
    assert str(request.url) == "http://localhost:11434/v1/embeddings"
    assert "dimensions" not in json.loads(request.content)
    assert "authorization" not in request.headers
    assert request.extensions["timeout"]["read"] == 120
    await emb.close()  # type: ignore[attr-defined]


# --- Spec 014 US2 (#32): clear errors from the embedding server

LOCAL = "http://localhost:11434/v1"


def _local_embedder(handler: object) -> OpenAICompatibleEmbedder:
    from openrag.core.config import EmbeddingConfig
    from openrag.indexing.factory import build_embedder

    emb = build_embedder(EmbeddingConfig(), transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    assert isinstance(emb, OpenAICompatibleEmbedder)
    return emb


def _raise(exc_type: type[httpx.RequestError]) -> object:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc_type("boom", request=request)

    return handler


@pytest.mark.parametrize(
    ("handler", "expected"),
    [
        (_raise(httpx.ConnectError), f"Could not reach the embedding model at {LOCAL}"),
        (_raise(httpx.ReadTimeout), "within 120 s; raise embeddings.timeout_seconds"),
        (
            lambda r: httpx.Response(
                404, json={"error": 'model "nomic-embed-text" not found, try pulling it first'}
            ),
            "run: ollama pull nomic-embed-text",
        ),
        (
            lambda r: httpx.Response(404, json={"error": {"code": "model_not_found"}}),
            "Embedding model 'nomic-embed-text' is not available",
        ),
        (lambda r: httpx.Response(500, json={"error": "oops"}), "failed (HTTP 500)"),
    ],
)
async def test_embedding_server_errors_are_clear(handler: object, expected: str) -> None:
    from openrag.embeddings import EmbeddingUnavailable

    with pytest.raises(EmbeddingUnavailable) as exc:
        await _local_embedder(handler).embed(["SECRET DOCUMENT TEXT"])
    assert expected in str(exc.value)
    assert "SECRET DOCUMENT TEXT" not in str(exc.value)
