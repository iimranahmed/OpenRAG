"""Embedder for any OpenAI-compatible /embeddings endpoint (OpenAI, Azure, Ollama, vLLM...)."""

from __future__ import annotations

import logging
from collections.abc import Sequence

import httpx

from openrag.embeddings.errors import EmbeddingUnavailable
from openrag.model_errors import names_missing_model

log = logging.getLogger(__name__)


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
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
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
            resp = await self._post(body)
            data = sorted(resp.json()["data"], key=lambda d: d["index"])
            for item in data:
                if len(item["embedding"]) != self.dimensions:
                    raise ValueError(
                        f"Model {self.model} returned {len(item['embedding'])} dimensions, "
                        f"config says {self.dimensions}"
                    )
                out.append(item["embedding"])
        return out

    async def _post(self, body: dict[str, object]) -> httpx.Response:
        """POST one batch; turn a server that isn't ready into a clear error (spec 014)."""
        try:
            resp = await self._client.post("/embeddings", json=body)
        except httpx.TimeoutException as exc:
            raise EmbeddingUnavailable(
                f"The embedding model did not answer within {self.timeout_seconds:g} s; "
                "raise embeddings.timeout_seconds"
            ) from exc
        except httpx.RequestError as exc:
            log.warning("Embedding server at %s unreachable: %s", self.base_url, exc)
            raise EmbeddingUnavailable(
                f"Could not reach the embedding model at {self.base_url}. "
                "Is Ollama (or the configured server) running?"
            ) from exc
        if resp.status_code < 400:
            return resp
        log.warning("Embedding server error %s: %s", resp.status_code, resp.text[:500])
        if names_missing_model(resp, self.model):
            raise EmbeddingUnavailable(
                f"Embedding model '{self.model}' is not available at {self.base_url}. "
                f"For Ollama, run: ollama pull {self.model}"
            )
        if resp.status_code in (401, 403):
            raise EmbeddingUnavailable(
                "The embedding model server rejected the key; check embeddings.api_key_env"
            )
        raise EmbeddingUnavailable(
            f"The embedding model server failed (HTTP {resp.status_code}); try again"
        )

    async def close(self) -> None:
        await self._client.aclose()
