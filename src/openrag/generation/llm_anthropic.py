"""Claude via the official Anthropic SDK (spec 003, research R2).

- Credentials are resolved by the SDK when the first request is made
  (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or an `ant auth login` profile), so creating
  this adapter never contacts anything and a missing key only affects /v1/query.
- No `temperature`: current Claude models reject non-default sampling values, and the
  SDK no longer accepts the parameter. Depth is set with `output_config.effort`.
- Server-side refusal fallbacks are on by default (`llm.fallbacks`).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from openrag.core.config import LLMConfig
from openrag.generation.errors import (
    LLMIncomplete,
    LLMNotConfigured,
    LLMRefused,
    LLMTimeout,
    LLMUnavailable,
)

log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from anthropic import AsyncAnthropic

_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FINISHED = frozenset({"end_turn", "stop_sequence"})  # stop reasons of a whole answer
# `ant auth login` stores a profile on the host, which a container can't see: name .env
# for Docker and keep the sign-in option for local runs (review of the T040 check, #32).
_NOT_CONFIGURED = (
    "Language model not configured: set ANTHROPIC_API_KEY (in Docker, in .env), "
    "or run `ant auth login` when running OpenRAG outside Docker"
)
_BUSY_STATUSES = {429, 503, 529}


class AnthropicLLM:
    def __init__(self, config: LLMConfig, client: AsyncAnthropic | Any | None = None) -> None:
        self.config = config
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                from anthropic import AsyncAnthropic
            except ImportError as exc:  # optional extra
                raise LLMNotConfigured(
                    "Language model not configured: install the Anthropic SDK "
                    '(pip install "openrag[anthropic]")'
                ) from exc
            self._client = AsyncAnthropic(
                timeout=self.config.timeout_seconds, max_retries=self.config.max_retries
            )
        return self._client

    async def complete(self, system: str, prompt: str) -> str:
        client = self._get_client()  # first: raises "not configured" if the SDK is missing
        import anthropic

        kwargs: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": self.config.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {"effort": self.config.effort},
        }
        if self.config.fallbacks:
            kwargs["betas"] = [_FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        try:
            response = await client.beta.messages.create(**kwargs)
        except TypeError as exc:  # raised by the SDK, before any request, without credentials
            if "authentication" in str(exc).lower():
                raise LLMNotConfigured(_NOT_CONFIGURED) from None
            raise
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
            log.warning("Anthropic rejected the credentials: %s %s", exc.status_code, exc.message)
            raise LLMNotConfigured(
                "Language model not configured: the Anthropic credentials were rejected"
            ) from exc
        except anthropic.RateLimitError as exc:
            log.warning("Anthropic rate limit: %s", exc.message)
            raise LLMUnavailable(
                "The language model provider is busy; try again", busy=True
            ) from exc
        except anthropic.APITimeoutError as exc:  # before APIConnectionError, its base class
            log.warning("Anthropic request timed out after %ss", self.config.timeout_seconds)
            raise LLMTimeout("The language model did not respond in time") from exc
        except anthropic.APIConnectionError as exc:
            log.warning("Anthropic unreachable: %s", exc)
            raise LLMUnavailable("The language model provider could not be reached") from exc
        except anthropic.APIStatusError as exc:
            log.warning("Anthropic error %s: %s", exc.status_code, exc.message)
            busy = exc.status_code in _BUSY_STATUSES
            raise LLMUnavailable(
                "The language model provider is busy; try again"
                if busy
                else "The language model provider failed; try again",
                busy=busy,
            ) from exc
        if response.stop_reason == "refusal":
            raise LLMRefused("The language model declined to answer this question.")
        text = "".join(block.text for block in response.content if block.type == "text")
        stop = response.stop_reason
        if stop not in _FINISHED or not text.strip():
            # Never present a cut-off or empty reply as an answer (review of #31). Only
            # the reasons known to mean "finished" pass, so a new reason can't slip by.
            log.warning(
                "Anthropic reply incomplete: stop_reason=%s, %d characters", stop, len(text)
            )
            if stop == "max_tokens":
                message = (
                    "The answer was cut off before it finished; raise llm.max_tokens and retry"
                )
            elif stop == "model_context_window_exceeded":
                message = (
                    "The answer was cut off: the question and passages are too long for "
                    "the model; ask a narrower question or retrieve fewer passages"
                )
            elif stop not in _FINISHED:
                message = "The language model stopped before it finished; try again"
            else:
                message = "The language model returned an empty answer; try again"
            raise LLMIncomplete(message)
        return text

    async def close(self) -> None:
        close = getattr(self._client, "close", None)
        if callable(close):
            await close()
