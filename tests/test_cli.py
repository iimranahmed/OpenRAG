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


def test_serve_with_a_bad_config_prints_one_line_not_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of #33: `openrag serve` should fail like `openrag sources` does."""
    monkeypatch.setenv("OPENRAG_CONFIG", str(tmp_path / "missing.yaml"))
    result = CliRunner().invoke(app, ["serve"])
    assert result.exit_code == 1
    assert "Error: Configuration file not found" in result.output
    assert "Traceback" not in result.output


# --- Spec 014 US4 (#32): `openrag models` tells `make models` what to pull


def test_models_prints_the_configured_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENRAG_CONFIG", raising=False)
    result = CliRunner().invoke(app, ["models"])  # no config file: the defaults
    assert result.exit_code == 0, result.output
    assert result.output.split() == ["llama3.1:8b", "nomic-embed-text"]

    cfg = tmp_path / "custom.yaml"
    cfg.write_text(
        "llm: {model: qwen2.5:14b}\nembeddings: {model: mxbai-embed-large, dimensions: 1024}\n"
    )
    result = CliRunner().invoke(app, ["models", "--config", str(cfg)])
    assert result.output.split() == ["qwen2.5:14b", "mxbai-embed-large"]


def test_models_skips_providers_that_are_not_served_locally(tmp_path: Path) -> None:
    cfg = tmp_path / "openrag.yaml"
    cfg.write_text("llm: {provider: anthropic}\nembeddings: {provider: hash}\n")
    result = CliRunner().invoke(app, ["models", "--config", str(cfg)])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == ""  # nothing for Ollama to pull

    cfg.write_text(
        "llm: {base_url: 'https://api.openai.com/v1', model: gpt-5}\n"
        "embeddings: {base_url: 'https://api.openai.com/v1', model: text-embedding-3-small,"
        " dimensions: 1536}\n"
    )
    result = CliRunner().invoke(app, ["models", "--config", str(cfg)])
    assert result.output.strip() == ""  # hosted models aren't pulled


def test_models_with_a_bad_config_exits_with_a_message(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["models", "--config", str(tmp_path / "nope.yaml")])
    assert result.exit_code == 1 and "nope.yaml" in result.output
    assert "Traceback" not in result.output
