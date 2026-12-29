"""CLI smoke test: the ad-hoc `search --path` source sets explicit public access (US2, R7)."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from openrag.cli import app


def test_search_path_indexes_and_finds(docs_dir: Path) -> None:
    result = CliRunner().invoke(app, ["search", "exponential backoff", "--path", str(docs_dir)])
    assert result.exit_code == 0, result.output
    assert "indexed 2 documents" in result.output
    assert "exponential backoff" in result.output


def test_sources_with_missing_config_file_exits_with_message(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["sources", "--config", str(tmp_path / "nope.yaml")])
    assert result.exit_code == 1
    assert "nope.yaml" in result.output
    assert "Traceback" not in result.output


def test_sources_without_any_config_lists_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENRAG_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, ["sources"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == ""


def test_search_with_missing_folder_exits_with_message(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    result = CliRunner().invoke(app, ["search", "x", "--path", str(missing)])
    assert result.exit_code == 1
    assert str(missing) in result.output
    assert "Traceback" not in result.output
