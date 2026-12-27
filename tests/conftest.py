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
