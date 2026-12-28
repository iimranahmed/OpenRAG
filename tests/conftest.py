from pathlib import Path

import pytest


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
