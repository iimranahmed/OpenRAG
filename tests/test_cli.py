"""CLI smoke test: the ad-hoc `search --path` source sets explicit public access (US2, R7)."""

from pathlib import Path

from typer.testing import CliRunner

from openrag.cli import app


def test_search_path_indexes_and_finds(docs_dir: Path) -> None:
    result = CliRunner().invoke(app, ["search", "exponential backoff", "--path", str(docs_dir)])
    assert result.exit_code == 0, result.output
    assert "indexed 2 documents" in result.output
    assert "exponential backoff" in result.output
