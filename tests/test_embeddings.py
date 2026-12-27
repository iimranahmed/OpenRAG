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
