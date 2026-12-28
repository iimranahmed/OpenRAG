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
