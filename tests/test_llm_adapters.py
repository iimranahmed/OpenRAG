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
    llm = AnthropicLLM(
        LLMConfig(provider="anthropic", effort="low", max_tokens=1234), client=fake_client(msgs)
    )
    assert await llm.complete("SYS", "PROMPT") == "Gateway timeouts back off [1]."
    k = msgs.kwargs
    assert (k["model"], k["max_tokens"], k["system"]) == ("claude-sonnet-5-5", 1234, "SYS")
    assert k["messages"] == [{"role": "user", "content": "PROMPT"}]
    assert k["output_config"] == {"effort": "low"}
    assert (k["betas"], k["fallbacks"]) == (["server-side-fallback-2026-07-01"], "default")
    assert "temperature" not in k and "thinking" not in k


async def test_anthropic_fallbacks_can_be_turned_off() -> None:
    msgs = FakeMessages(message())
    await AnthropicLLM(
        LLMConfig(provider="anthropic", fallbacks=False), client=fake_client(msgs)
    ).complete("s", "p")
    assert "fallbacks" not in msgs.kwargs and "betas" not in msgs.kwargs


async def test_anthropic_refusal() -> None:
    msgs = FakeMessages(message("", stop="refusal"))
    with pytest.raises(LLMRefused):
        await AnthropicLLM(LLMConfig(provider="anthropic"), client=fake_client(msgs)).complete(
            "s", "p"
        )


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
    llm = AnthropicLLM(
        LLMConfig(provider="anthropic"), client=fake_client(FakeMessages(error=error))
    )
    with pytest.raises(expected) as exc:
        await llm.complete("s", "p")
    if status is not None:
        assert exc.value.status == status  # type: ignore[attr-defined]


async def test_anthropic_without_credentials_is_not_configured(no_llm_credentials: None) -> None:
    llm = AnthropicLLM(LLMConfig(timeout_seconds=5, max_retries=0))  # real SDK client, built lazily
    # Names .env for Docker, where an `ant auth login` profile on the host isn't visible.
    with pytest.raises(LLMNotConfigured, match=r"ANTHROPIC_API_KEY \(in Docker, in \.env\)"):
        await llm.complete("s", "p")  # fails before any network call
    await llm.close()


def test_anthropic_adapter_is_lazy(no_llm_credentials: None) -> None:
    llm = AnthropicLLM(LLMConfig(provider="anthropic"))
    assert llm._client is None  # constructing it contacts nothing


def openai_llm(
    handler: Any, monkeypatch: pytest.MonkeyPatch, key: str | None = "sk-test"
) -> OpenAICompatibleLLM:
    if key is None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPENAI_API_KEY", key)
    # A hosted-style server with a key: the key variable is named explicitly (spec 014).
    cfg = LLMConfig(
        provider="openai",
        model="llama3.1",
        base_url="http://llm.local/v1",
        api_key_env="OPENAI_API_KEY",
        temperature=0.2,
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

    # A keyless local server (Ollama, vLLM) is configured with api_key_env: "".
    cfg = LLMConfig(
        provider="openai", model="llama3.1", base_url="http://llm.local/v1", api_key_env=""
    )
    await OpenAICompatibleLLM(cfg, transport=httpx.MockTransport(handler)).complete("s", "p")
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
    assert isinstance(build_llm(LLMConfig(provider="anthropic")), AnthropicLLM)
    assert isinstance(build_llm(LLMConfig(provider="openai", model="m")), OpenAICompatibleLLM)


# --- Review of #31


async def test_anthropic_cut_off_or_empty_reply_is_incomplete() -> None:
    from openrag.generation.errors import LLMIncomplete

    for msg in (message("Half a sent", stop="max_tokens"), message("", stop="end_turn")):
        llm = AnthropicLLM(LLMConfig(provider="anthropic"), client=fake_client(FakeMessages(msg)))
        with pytest.raises(LLMIncomplete):
            await llm.complete("s", "p")


async def test_anthropic_without_the_sdk_is_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "anthropic", None)  # import anthropic -> ImportError
    with pytest.raises(LLMNotConfigured, match="openrag\\[anthropic\\]"):
        await AnthropicLLM(LLMConfig(provider="anthropic")).complete("s", "p")


async def test_anthropic_errors_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    caplog.set_level(logging.WARNING, logger="openrag.generation")
    err = anthropic.NotFoundError("model: claude-typo not found", response=resp(404), body=None)
    with pytest.raises(LLMUnavailable):
        await AnthropicLLM(
            LLMConfig(provider="anthropic"), client=fake_client(FakeMessages(error=err))
        ).complete("s", "p")
    assert any("404" in r.getMessage() and "claude-typo" in r.getMessage() for r in caplog.records)


async def test_openai_cut_off_or_empty_reply_is_incomplete(monkeypatch: pytest.MonkeyPatch) -> None:
    from openrag.generation.errors import LLMIncomplete

    for choice in (
        {"message": {"content": "Half"}, "finish_reason": "length"},
        {"message": {"content": ""}, "finish_reason": "stop"},
    ):
        llm = openai_llm(
            lambda r, c=choice: httpx.Response(200, json={"choices": [c]}), monkeypatch
        )
        with pytest.raises(LLMIncomplete):
            await llm.complete("s", "p")


async def test_openai_missing_key_is_caught_before_sending(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[httpx.Request] = []

    def handler(r: httpx.Request) -> httpx.Response:
        sent.append(r)
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    llm = openai_llm(handler, monkeypatch, key=None)  # api_key_env=OPENAI_API_KEY, unset
    with pytest.raises(LLMNotConfigured, match="OPENAI_API_KEY"):
        await llm.complete("s", "p")
    assert sent == []  # passages never left the machine


async def test_openai_token_parameter_and_temperature_are_configurable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setenv("OPENAI_API_KEY", "k")
    cfg = LLMConfig(
        provider="openai",
        model="o-model",
        token_param="max_completion_tokens",
        send_temperature=False,
    )
    await OpenAICompatibleLLM(cfg, transport=httpx.MockTransport(handler)).complete("s", "p")
    assert seen["max_completion_tokens"] == 4096
    assert "max_tokens" not in seen and "temperature" not in seen


async def test_openai_errors_are_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    caplog.set_level(logging.WARNING, logger="openrag.generation")
    llm = openai_llm(
        lambda r: httpx.Response(404, json={"error": "model llama9 not found"}), monkeypatch
    )
    with pytest.raises(LLMUnavailable):
        await llm.complete("s", "p")
    assert any("404" in r.getMessage() and "llama9" in r.getMessage() for r in caplog.records)


# --- Tushar's re-review of #31: every way a reply can be cut off; OpenAI retries


@pytest.mark.parametrize(
    ("stop", "match"),
    [
        ("max_tokens", "raise llm.max_tokens"),
        ("model_context_window_exceeded", "too long for the model"),
        ("pause_turn", "stopped before it finished"),  # any reason not known to mean "done"
        ("some_future_reason", "stopped before it finished"),
    ],
)
async def test_anthropic_only_finished_stop_reasons_are_answers(stop: str, match: str) -> None:
    from openrag.generation.errors import LLMIncomplete

    llm = AnthropicLLM(
        LLMConfig(provider="anthropic"),
        client=fake_client(FakeMessages(message("Half", stop=stop))),
    )
    with pytest.raises(LLMIncomplete, match=match):
        await llm.complete("s", "p")


@pytest.mark.parametrize("stop", ["end_turn", "stop_sequence"])
async def test_anthropic_finished_stop_reasons_return_the_text(stop: str) -> None:
    llm = AnthropicLLM(
        LLMConfig(provider="anthropic"),
        client=fake_client(FakeMessages(message("Done.", stop=stop))),
    )
    assert await llm.complete("s", "p") == "Done."


@pytest.mark.parametrize(
    ("finish", "match"),
    [
        ("length", "raise llm.max_tokens"),
        ("content_filter", "content filter"),
        ("tool_calls", "stopped before it finished"),
    ],
)
async def test_openai_only_finished_replies_are_answers(
    monkeypatch: pytest.MonkeyPatch, finish: str, match: str
) -> None:
    from openrag.generation.errors import LLMIncomplete

    choice = {"message": {"content": "Half"}, "finish_reason": finish}
    llm = openai_llm(lambda r: httpx.Response(200, json={"choices": [choice]}), monkeypatch)
    with pytest.raises(LLMIncomplete, match=match):
        await llm.complete("s", "p")


async def test_openai_missing_finish_reason_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Some OpenAI-compatible servers leave finish_reason out of a finished reply."""
    llm = openai_llm(
        lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}),
        monkeypatch,
    )
    assert await llm.complete("s", "p") == "ok"


def _flaky(failures: list[Any]):  # type: ignore[no-untyped-def]
    """A handler that fails with each item of ``failures`` in turn, then answers."""
    calls: list[int] = []

    def handler(r: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) <= len(failures):
            f = failures[len(calls) - 1]
            if isinstance(f, int):
                return httpx.Response(f, json={"error": "x"})
            raise f(r)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    return handler, calls


def _openai(handler, monkeypatch, retries: int):  # type: ignore[no-untyped-def]
    from openrag.generation import llm_openai

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(llm_openai.asyncio, "sleep", no_sleep)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    cfg = LLMConfig(
        provider="openai", model="m", base_url="http://llm.local/v1", max_retries=retries
    )
    return OpenAICompatibleLLM(cfg, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    "failure",
    [
        503,
        429,
        500,
        lambda r: httpx.ConnectError("refused", request=r),
        lambda r: httpx.ReadTimeout("slow", request=r),
    ],
)
async def test_openai_retries_busy_and_failed_requests(
    monkeypatch: pytest.MonkeyPatch, failure: Any
) -> None:
    handler, calls = _flaky([failure, failure, failure])
    assert await _openai(handler, monkeypatch, retries=3).complete("s", "p") == "ok"
    assert len(calls) == 4  # three failures, then the answer


async def test_openai_gives_up_after_max_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    handler, calls = _flaky([503] * 10)
    with pytest.raises(LLMUnavailable) as exc:
        await _openai(handler, monkeypatch, retries=2).complete("s", "p")
    assert exc.value.status == 503 and len(calls) == 3


@pytest.mark.parametrize("status", [400, 401, 404])
async def test_openai_does_not_retry_requests_that_would_fail_again(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    handler, calls = _flaky([status] * 10)
    with pytest.raises((LLMUnavailable, LLMNotConfigured)):
        await _openai(handler, monkeypatch, retries=3).complete("s", "p")
    assert len(calls) == 1


# --- Spec 014 US2 (#32): clear errors for a local model server

LOCAL = "http://localhost:11434/v1"


def local_llm(handler: Any, **fields: Any) -> OpenAICompatibleLLM:
    """The default settings (Ollama on this machine), with the network replaced."""
    return OpenAICompatibleLLM(LLMConfig(**fields), transport=httpx.MockTransport(handler))


def reply(text: str = "ok", usage: dict[str, int] | None = None) -> httpx.Response:
    body: dict[str, Any] = {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    if usage is not None:
        body["usage"] = usage
    return httpx.Response(200, json=body)


async def test_unreachable_local_server_is_503_and_names_the_address() -> None:
    def down(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=r)

    with pytest.raises(LLMUnavailable) as exc:
        await local_llm(down, max_retries=0).complete("s", "SECRET PROMPT")
    assert exc.value.status == 503
    assert LOCAL in str(exc.value) and "Is Ollama" in str(exc.value)
    assert "SECRET PROMPT" not in str(exc.value)


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"message": 'model "llama3.1:8b" not found, try pulling it first'}},
        {
            "error": {
                "message": "The model `llama3.1:8b` does not exist or you do not have access.",
                "code": "model_not_found",
            }
        },
    ],
)
async def test_missing_model_names_the_pull_command(body: dict[str, Any]) -> None:
    from openrag.generation.errors import LLMModelMissing

    llm = local_llm(lambda r: httpx.Response(404, json=body))
    with pytest.raises(LLMModelMissing) as exc:
        await llm.complete("s", "SECRET PROMPT")
    message = str(exc.value)
    assert "'llama3.1:8b'" in message and LOCAL in message
    assert "ollama pull llama3.1:8b" in message and "SECRET PROMPT" not in message


async def test_other_404_is_not_a_missing_model() -> None:
    llm = local_llm(lambda r: httpx.Response(404, json={"error": "no such route"}))
    with pytest.raises(LLMUnavailable):
        await llm.complete("s", "p")


async def test_timeout_names_the_setting() -> None:
    def slow(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=r)

    with pytest.raises(LLMTimeout, match=r"300 s; raise llm.timeout_seconds"):
        await local_llm(slow, max_retries=0).complete("s", "p")


async def test_truncated_prompt_is_an_error_not_an_answer() -> None:
    from openrag.generation.errors import LLMContextTruncated

    prompt = "ledger reconciliation notes " * 1500  # ~42,000 bytes, about 10,500 tokens
    llm = local_llm(lambda r: reply("A confident answer.", {"prompt_tokens": 4096}))
    with pytest.raises(LLMContextTruncated) as exc:
        await llm.complete("s", prompt)
    message = str(exc.value)
    assert "OLLAMA_CONTEXT_LENGTH" in message and "llm.context_tokens" in message
    assert "4096" in message and "confident" not in message and "ledger" not in message


@pytest.mark.parametrize(
    ("prompt", "usage"),
    [
        ("ledger reconciliation notes " * 1000, None),  # the server reports no usage
        ("ledger reconciliation notes " * 1000, {"prompt_tokens": 6500}),  # plausible count
        ("short question", {"prompt_tokens": 3}),  # too small to judge
        # The sizes seen in the real-model run of 2026-12-31: ~5,500 bytes, ~1,300 tokens.
        ("x" * 5500, {"prompt_tokens": 1300}),
    ],
)
async def test_plausible_prompt_counts_pass(prompt: str, usage: dict[str, int] | None) -> None:
    assert await local_llm(lambda r: reply("fine", usage)).complete("s", prompt) == "fine"
