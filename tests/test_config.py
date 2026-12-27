from pathlib import Path

import pytest

from openrag.core.config import load_config


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    assert load_config(tmp_path / "nope.yaml").sources == []


def test_env_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VS_URL", "postgresql://x")
    cfg_file = tmp_path / "openrag.yaml"
    cfg_file.write_text(
        "vector_store: {type: pgvector, url: '${VS_URL}'}\n"
        "sources:\n  - {type: files, name: d, options: {path: /tmp}}\n"
    )
    cfg = load_config(cfg_file)
    assert cfg.vector_store.url == "postgresql://x"
    assert cfg.sources[0].name == "d"


def test_example_config_parses() -> None:
    assert load_config(Path(__file__).parent.parent / "openrag.yaml.example").sources
