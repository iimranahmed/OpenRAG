"""Any OpenAI-compatible chat endpoint: OpenAI, Azure OpenAI, Ollama, vLLM (research R3)."""

from __future__ import annotations

import logging
import os

import httpx

from openrag.core.config import LLMConfig
from openrag.generation.errors import LLMIncomplete, LLMNotConfigured, LLMTimeout, LLMUnavailable

log = logging.getLogger(__name__)


class OpenAICompatibleLLM:
    def __init__(
        self, config: LLMConfig, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.config = config
        key = os.environ.get(config.api_key_env, "") if config.api_key_env else ""
        self._missing_key = bool(config.api_key_env) and not key
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._client = httpx.AsyncClient(
            base_url=config.base_url.rstrip("/"),
            headers=headers,
            timeout=config.timeout_seconds,
            transport=transport,
        )

    async def complete(self, system: str, prompt: str) -> str:
        if self._missing_key:  # never send passages without the configured key (review #31)
            raise LLMNotConfigured(
                f"Language model not configured: set {self.config.api_key_env} "
                '(or set llm.api_key_env: "" for a server that needs no key)'
            )
        body: dict[str, object] = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            self.config.token_param: self.config.max_tokens,
        }
        if self.config.send_temperature:
            body["temperature"] = self.config.temperature
        try:
            response = await self._client.post("/chat/completions", json=body)
        except httpx.TimeoutException as exc:
            log.warning("LLM request to %s timed out", self.config.base_url)
            raise LLMTimeout("The language model did not respond in time") from exc
        except httpx.RequestError as exc:
            log.warning("LLM provider at %s unreachable: %s", self.config.base_url, exc)
            raise LLMUnavailable("The language model provider could not be reached") from exc
        if response.status_code >= 400:
            log.warning("LLM provider error %s: %s", response.status_code, response.text[:500])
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
            choice = response.json()["choices"][0]
            text = str(choice["message"]["content"] or "")
        except (ValueError, KeyError, IndexError, TypeError):
            raise LLMUnavailable("The language model provider sent an unexpected reply") from None
        finish = choice.get("finish_reason")
        if finish == "length" or not text.strip():
            log.warning("LLM reply incomplete: finish_reason=%s, %d characters", finish, len(text))
            raise LLMIncomplete(
                "The answer was cut off before it finished; raise llm.max_tokens and retry"
                if finish == "length"
                else "The language model returned an empty answer; try again"
            )
        return text

    async def close(self) -> None:
        await self._client.aclose()
