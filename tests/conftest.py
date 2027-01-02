from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from openrag.core.config import EmbeddingConfig, OpenRAGConfig

# The default model server (spec 014). No test may reach it: tests use fakes or an
# httpx.MockTransport (FR-020). Real transports to these addresses fail the test.
_MODEL_SERVER_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
_MODEL_SERVER_PORT = 11434


def _is_model_server(url: httpx.URL) -> bool:
    return url.host in _MODEL_SERVER_HOSTS and url.port == _MODEL_SERVER_PORT


@pytest.fixture(autouse=True)
def no_model_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Fail any test that sends a real request to the default model server."""
    attempts: list[str] = []
    real_async = httpx.AsyncHTTPTransport.handle_async_request
    real_sync = httpx.HTTPTransport.handle_request

    async def guarded_async(self: Any, request: httpx.Request) -> httpx.Response:
        if _is_model_server(request.url):
            attempts.append(str(request.url))
            raise AssertionError(f"test tried to reach the model server: {request.url}")
        return await real_async(self, request)

    def guarded_sync(self: Any, request: httpx.Request) -> httpx.Response:
        if _is_model_server(request.url):
            attempts.append(str(request.url))
            raise AssertionError(f"test tried to reach the model server: {request.url}")
        return real_sync(self, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", guarded_async)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", guarded_sync)
    yield attempts
    assert not attempts, f"test tried to reach the model server: {attempts}"


def hash_config(**fields: Any) -> OpenRAGConfig:
    """An OpenRAGConfig with the offline hash embedder chosen explicitly (FR-021), so a
    test never depends on the default embedder."""
    fields.setdefault("embeddings", EmbeddingConfig(provider="hash"))
    return OpenRAGConfig(**fields)


@pytest.fixture
def docs_dir(tmp_path: Path) -> Path:
    (tmp_path / "payments.md").write_text(
        "# Payments\n\nOverview of the payments service.\n\n"
        "## Retry policy\n\nWe use exponential backoff for gateway timeouts.\n"
    )
    (tmp_path / "onboarding.txt").write_text("Welcome to the team. Read the handbook first.\n")
    (tmp_path / "ignored.bin").write_bytes(b"\x00\x01")
    return tmp_path


RESTRICTED_TEXT = "Quarterly ledger reconciliation for the payments vault."
PUBLIC_TEXT = "The team lunch menu changes every Friday."


@pytest.fixture
def two_sources(tmp_path: Path) -> tuple[Path, Path]:
    """A restricted folder (payments ledger) and a public folder (lunch menu)."""
    restricted, public = tmp_path / "restricted", tmp_path / "public"
    restricted.mkdir()
    public.mkdir()
    (restricted / "ledger.md").write_text(f"# Ledger\n\n{RESTRICTED_TEXT}\n")
    (public / "lunch.md").write_text(f"# Lunch\n\n{PUBLIC_TEXT}\n")
    return restricted, public


class FakeLLM:
    """Test double for the LLM protocol: scripted replies, records every prompt.

    No network, no key (constitution: tests never need an API key).
    """

    def __init__(self, reply: str = "NO_ANSWER", error: Exception | None = None) -> None:
        self.reply = reply
        self.error = error
        self.calls: list[tuple[str, str]] = []

    async def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))
        if self.error is not None:
            raise self.error
        return self.reply

    async def close(self) -> None:
        return None


@pytest.fixture
def no_llm_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make sure nothing can reach a real model: no keys, no `ant auth login` profile."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
