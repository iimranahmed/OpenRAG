"""Any OpenAI-compatible chat endpoint: OpenAI, Azure OpenAI, Ollama, vLLM (research R3)."""

from __future__ import annotations

import os

import httpx

from openrag.core.config import LLMConfig
from openrag.generation.errors import LLMNotConfigured, LLMTimeout, LLMUnavailable


class OpenAICompatibleLLM:
    def __init__(
        self, config: LLMConfig, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.config = config
        key = os.environ.get(config.api_key_env, "") if config.api_key_env else ""
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._client = httpx.AsyncClient(
            base_url=config.base_url.rstrip("/"),
            headers=headers,
            timeout=config.timeout_seconds,
            transport=transport,
        )

    async def complete(self, system: str, prompt: str) -> str:
        body = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        try:
            response = await self._client.post("/chat/completions", json=body)
        except httpx.TimeoutException:
            raise LLMTimeout("The language model did not respond in time") from None
        except httpx.RequestError:
            raise LLMUnavailable("The language model provider could not be reached") from None
        if response.status_code in (401, 403):
            raise LLMNotConfigured(
                "Language model not configured: the provider rejected the key"
                + (f" in {self.config.api_key_env}" if self.config.api_key_env else "")
            )
        if response.status_code in (429, 503):
            raise LLMUnavailable("The language model provider is busy; try again", busy=True)
        if response.status_code >= 400:
            raise LLMUnavailable("The language model provider failed; try again")
        try:
            return str(response.json()["choices"][0]["message"]["content"] or "")
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMUnavailable("The language model provider sent an unexpected reply") from None

    async def close(self) -> None:
        await self._client.aclose()
