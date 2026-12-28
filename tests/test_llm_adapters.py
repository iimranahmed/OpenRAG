"""LLM adapters at their SDK/HTTP boundary; no network, no keys (spec 003 US4)."""

import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import httpx2
import pytest

from openrag.core.config import LLMConfig
from openrag.generation.errors import LLMNotConfigured, LLMRefused, LLMTimeout, LLMUnavailable
from openrag.generation.factory import build_llm
from openrag.generation.llm_anthropic import AnthropicLLM
from openrag.generation.llm_openai import OpenAICompatibleLLM

REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def resp(status: int) -> httpx2.Response:
    return httpx2.Response(status, request=REQ)


class FakeMessages:
    def __init__(self, result: Any = None, error: Exception | None = None) -> None:
        self.result, self.error, self.kwargs = result, error, {}

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.result


def fake_client(messages: FakeMessages) -> Any:
    return SimpleNamespace(beta=SimpleNamespace(messages=messages), close=None)


def message(text: str = "Answer [1].", stop: str = "end_turn") -> Any:
    return SimpleNamespace(
        stop_reason=stop,
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
    )


async def test_anthropic_request_shape_and_text_extraction() -> None:
    msgs = FakeMessages(message("Gateway timeouts back off [1]."))
    llm = AnthropicLLM(LLMConfig(effort="low", max_tokens=1234), client=fake_client(msgs))
    assert await llm.complete("SYS", "PROMPT") == "Gateway timeouts back off [1]."
    k = msgs.kwargs
    assert (k["model"], k["max_tokens"], k["system"]) == ("claude-sonnet-5-5", 1234, "SYS")
    assert k["messages"] == [{"role": "user", "content": "PROMPT"}]
    assert k["output_config"] == {"effort": "low"}
    assert (k["betas"], k["fallbacks"]) == (["server-side-fallback-2026-07-01"], "default")
    assert "temperature" not in k and "thinking" not in k


async def test_anthropic_fallbacks_can_be_turned_off() -> None:
    msgs = FakeMessages(message())
    await AnthropicLLM(LLMConfig(fallbacks=False), client=fake_client(msgs)).complete("s", "p")
    assert "fallbacks" not in msgs.kwargs and "betas" not in msgs.kwargs


async def test_anthropic_refusal() -> None:
    msgs = FakeMessages(message("", stop="refusal"))
    with pytest.raises(LLMRefused):
        await AnthropicLLM(LLMConfig(), client=fake_client(msgs)).complete("s", "p")


@pytest.mark.parametrize(
    ("error", "expected", "status"),
    [
        (
            anthropic.AuthenticationError("bad key", response=resp(401), body=None),
            LLMNotConfigured,
            None,
        ),
        (
            anthropic.PermissionDeniedError("nope", response=resp(403), body=None),
            LLMNotConfigured,
            None,
        ),
        (anthropic.RateLimitError("slow down", response=resp(429), body=None), LLMUnavailable, 503),
        (
            anthropic.APIStatusError("overloaded", response=resp(529), body=None),
            LLMUnavailable,
            503,
        ),
        (anthropic.APIStatusError("boom", response=resp(500), body=None), LLMUnavailable, 502),
        (anthropic.APITimeoutError(request=REQ), LLMTimeout, None),
        (anthropic.APIConnectionError(request=REQ), LLMUnavailable, 502),
    ],
)
async def test_anthropic_error_mapping(
    error: Exception, expected: type, status: int | None
) -> None:
    llm = AnthropicLLM(LLMConfig(), client=fake_client(FakeMessages(error=error)))
    with pytest.raises(expected) as exc:
        await llm.complete("s", "p")
    if status is not None:
        assert exc.value.status == status  # type: ignore[attr-defined]


async def test_anthropic_without_credentials_is_not_configured(no_llm_credentials: None) -> None:
    llm = AnthropicLLM(LLMConfig(timeout_seconds=5, max_retries=0))  # real SDK client, built lazily
    with pytest.raises(LLMNotConfigured, match="ANTHROPIC_API_KEY"):
        await llm.complete("s", "p")  # fails before any network call
    await llm.close()


def test_anthropic_adapter_is_lazy(no_llm_credentials: None) -> None:
    llm = AnthropicLLM(LLMConfig())
    assert llm._client is None  # constructing it contacts nothing


def openai_llm(
    handler: Any, monkeypatch: pytest.MonkeyPatch, key: str | None = "sk-test"
) -> OpenAICompatibleLLM:
    if key is None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPENAI_API_KEY", key)
    cfg = LLMConfig(
        provider="openai", model="llama3.1", base_url="http://llm.local/v1", temperature=0.2
    )
    return OpenAICompatibleLLM(cfg, transport=httpx.MockTransport(handler))


async def test_openai_compatible_request_and_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "Local answer [1]."}}]}
        )

    llm = openai_llm(handler, monkeypatch)
    assert await llm.complete("SYS", "PROMPT") == "Local answer [1]."
    assert seen["url"] == "http://llm.local/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-test"
    body = seen["body"]
    assert body["model"] == "llama3.1" and body["temperature"] == 0.2 and body["max_tokens"] == 4096
    assert body["messages"] == [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "PROMPT"},
    ]
    await llm.close()


async def test_openai_compatible_without_key_sends_no_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    await openai_llm(handler, monkeypatch, key=None).complete("s", "p")
    assert seen["auth"] is None


@pytest.mark.parametrize(
    ("status", "expected", "code"),
    [
        (401, LLMNotConfigured, None),
        (403, LLMNotConfigured, None),
        (429, LLMUnavailable, 503),
        (500, LLMUnavailable, 502),
    ],
)
async def test_openai_compatible_error_mapping(
    monkeypatch: pytest.MonkeyPatch, status: int, expected: type, code: int | None
) -> None:
    llm = openai_llm(lambda r: httpx.Response(status, json={"error": "x"}), monkeypatch)
    with pytest.raises(expected) as exc:
        await llm.complete("s", "p")
    if code is not None:
        assert exc.value.status == code  # type: ignore[attr-defined]


async def test_openai_compatible_timeout_and_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=r)

    def down(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=r)

    with pytest.raises(LLMTimeout):
        await openai_llm(timeout, monkeypatch).complete("s", "p")
    with pytest.raises(LLMUnavailable):
        await openai_llm(down, monkeypatch).complete("s", "p")


def test_factory_picks_the_configured_provider(no_llm_credentials: None) -> None:
    assert isinstance(build_llm(LLMConfig()), AnthropicLLM)
    assert isinstance(build_llm(LLMConfig(provider="openai", model="m")), OpenAICompatibleLLM)
