"""Any OpenAI-compatible chat endpoint: OpenAI, Azure OpenAI, Ollama, vLLM (research R3)."""

from __future__ import annotations

import asyncio
import logging
import os

import httpx

from openrag.core.config import LLMConfig
from openrag.generation.errors import (
    LLMContextTruncated,
    LLMIncomplete,
    LLMModelMissing,
    LLMNotConfigured,
    LLMTimeout,
    LLMUnavailable,
)
from openrag.model_errors import names_missing_model

log = logging.getLogger(__name__)

# Retried like the Anthropic SDK does, up to llm.max_retries times (review of #31).
_RETRY_STATUSES = frozenset({408, 409, 429})
_MAX_BACKOFF = 8.0

# Truncation check (spec 014 research R4). Without the model's tokenizer OpenRAG can only
# estimate the tokens it sent (UTF-8 bytes / 4). A server that reports processing fewer
# than 60% of that estimate cut the prompt; prompts under ~1,024 estimated tokens are too
# small to judge and fit every window anyway. A cut of less than ~40% is not detected.
_BYTES_PER_TOKEN = 4
_TRUNCATED_BELOW = 0.6
_MIN_JUDGED_TOKENS = 1024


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
        response = await self._post(body)
        if response.status_code >= 400:
            log.warning("LLM provider error %s: %s", response.status_code, response.text[:500])
        if names_missing_model(response, self.config.model):
            model = self.config.model
            raise LLMModelMissing(
                f"Model '{model}' is not available at {self.config.base_url}. "
                f"For Ollama, run: ollama pull {model}"
            )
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
        self._check_not_truncated(response, system, prompt)
        finish = choice.get("finish_reason")
        # Only "stop" means finished; some compatible servers leave the field out.
        if finish not in ("stop", None) or not text.strip():
            log.warning("LLM reply incomplete: finish_reason=%s, %d characters", finish, len(text))
            if finish == "length":
                message = (
                    "The answer was cut off before it finished; raise llm.max_tokens and retry"
                )
            elif finish == "content_filter":
                message = "The provider's content filter stopped the answer before it finished"
            elif finish not in ("stop", None):
                message = "The language model stopped before it finished; try again"
            else:
                message = "The language model returned an empty answer; try again"
            raise LLMIncomplete(message)
        return text

    def _check_not_truncated(self, response: httpx.Response, system: str, prompt: str) -> None:
        """Refuse an answer written from a prompt the server cut to fit its window."""
        try:
            counted = int(response.json()["usage"]["prompt_tokens"])
        except (ValueError, KeyError, TypeError):
            return  # not every server reports usage
        sent = len((system + prompt).encode()) // _BYTES_PER_TOKEN
        if sent <= _MIN_JUDGED_TOKENS or counted >= _TRUNCATED_BELOW * sent:
            return
        log.warning("LLM prompt truncated: server counted %d tokens, sent about %d", counted, sent)
        window = self.config.context_tokens
        raise LLMContextTruncated(
            f"The model server cut the prompt to {counted} tokens (sent about {sent}). "
            f"Raise its context window to at least llm.context_tokens ({window}); "
            f"for Ollama set OLLAMA_CONTEXT_LENGTH={window} and restart it"
        )

    async def _post(self, body: dict[str, object]) -> httpx.Response:
        """POST the request, retrying timeouts, connection errors and busy or failed
        responses up to ``llm.max_retries`` times with exponential backoff."""
        retries = self.config.max_retries
        for attempt in range(retries + 1):
            last = attempt == retries
            try:
                response = await self._client.post("/chat/completions", json=body)
            except httpx.TimeoutException as exc:
                log.warning("LLM request to %s timed out", self.config.base_url)
                if last:
                    raise LLMTimeout(
                        "The language model did not answer within "
                        f"{self.config.timeout_seconds:g} s; raise llm.timeout_seconds"
                    ) from exc
            except httpx.RequestError as exc:
                log.warning("LLM provider at %s unreachable: %s", self.config.base_url, exc)
                if last:
                    raise LLMUnavailable(
                        f"Could not reach the language model at {self.config.base_url}. "
                        "Is Ollama (or the configured server) running?",
                        status=503,
                    ) from exc
            else:
                code = response.status_code
                if last or not (code in _RETRY_STATUSES or code >= 500):
                    return response
                log.warning("LLM provider error %s; retrying", code)
            await asyncio.sleep(min(0.5 * 2**attempt, _MAX_BACKOFF))
        raise AssertionError("unreachable")  # the last attempt returns or raises

    async def close(self) -> None:
        await self._client.aclose()
