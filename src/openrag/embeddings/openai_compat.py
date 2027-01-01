"""Embedder for any OpenAI-compatible /embeddings endpoint (OpenAI, Azure, Ollama, vLLM...)."""

from __future__ import annotations

from collections.abc import Sequence

import httpx


class OpenAICompatibleEmbedder:
    def __init__(
        self,
        model: str,
        dimensions: int,
        api_key: str = "",
        base_url: str = "https://api.openai.com/v1",
        batch_size: int = 64,
        client: httpx.AsyncClient | None = None,
        send_dimensions: bool = True,
        provider: str = "openai",
        timeout_seconds: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.model = model
        self.identity = f"{provider}/{model}"
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.send_dimensions = send_dimensions
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=timeout_seconds,
            transport=transport,
        )

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            body: dict[str, object] = {
                "model": self.model,
                "input": list(texts[i : i + self.batch_size]),
            }
            if self.send_dimensions:
                body["dimensions"] = self.dimensions
            resp = await self._client.post("/embeddings", json=body)
            resp.raise_for_status()
            data = sorted(resp.json()["data"], key=lambda d: d["index"])
            for item in data:
                if len(item["embedding"]) != self.dimensions:
                    raise ValueError(
                        f"Model {self.model} returned {len(item['embedding'])} dimensions, "
                        f"config says {self.dimensions}"
                    )
                out.append(item["embedding"])
        return out

    async def close(self) -> None:
        await self._client.aclose()
