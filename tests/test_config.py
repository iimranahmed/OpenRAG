import os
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
        "sources:\n  - {type: files, name: d, options: {path: /tmp}, access: {public: true}}\n"
    )
    cfg = load_config(cfg_file)
    assert cfg.vector_store.url == "postgresql://x"
    assert cfg.sources[0].name == "d"


def test_example_config_parses() -> None:
    assert load_config(Path(__file__).parent.parent / "openrag.yaml.example").sources


def test_dotenv_is_loaded_from_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENRAG_TEST_DOTENV_URL", raising=False)
    (tmp_path / ".env").write_text("OPENRAG_TEST_DOTENV_URL=postgresql://from-dotenv\n")
    (tmp_path / "openrag.yaml").write_text(
        "vector_store: {type: pgvector, url: '${OPENRAG_TEST_DOTENV_URL}'}\n"
    )
    monkeypatch.chdir(tmp_path)
    assert load_config("openrag.yaml").vector_store.url == "postgresql://from-dotenv"
    assert "OPENRAG_TEST_DOTENV_URL" not in os.environ  # read, not loaded


def test_real_environment_wins_over_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENRAG_TEST_DOTENV_URL", "postgresql://from-env")
    (tmp_path / ".env").write_text("OPENRAG_TEST_DOTENV_URL=postgresql://from-dotenv\n")
    (tmp_path / "openrag.yaml").write_text(
        "vector_store: {type: pgvector, url: '${OPENRAG_TEST_DOTENV_URL}'}\n"
    )
    monkeypatch.chdir(tmp_path)
    assert load_config("openrag.yaml").vector_store.url == "postgresql://from-env"


def test_config_file_with_unprotected_source_is_refused(tmp_path: Path) -> None:
    from pydantic import ValidationError

    cfg_file = tmp_path / "openrag.yaml"
    cfg_file.write_text("sources:\n  - {type: files, name: private-notes, options: {path: /tmp}}\n")
    with pytest.raises(ValidationError, match="private-notes"):
        load_config(cfg_file)


# --- Spec 004 US1 (#25): duplicate source names


def _src(name: str) -> dict[str, object]:
    return {"type": "files", "name": name, "options": {"path": "/tmp"}, "access": {"public": True}}


def test_duplicate_source_names_are_refused() -> None:
    from pydantic import ValidationError

    from openrag.core.config import OpenRAGConfig

    with pytest.raises(ValidationError, match=r"Duplicate source names: docs \(each name"):
        OpenRAGConfig.model_validate({"sources": [_src("docs"), _src("docs")]})
    with pytest.raises(ValidationError, match="Duplicate source names: docs, repo"):
        OpenRAGConfig.model_validate(
            {"sources": [_src("repo"), _src("docs"), _src("repo"), _src("docs"), _src("repo")]}
        )


def test_names_differing_in_case_and_unique_names_are_fine() -> None:
    from openrag.core.config import OpenRAGConfig

    cfg = OpenRAGConfig.model_validate({"sources": [_src("docs"), _src("Docs"), _src("repo")]})
    assert [s.name for s in cfg.sources] == ["docs", "Docs", "repo"]


def test_duplicate_names_fail_config_loading_and_app_startup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic import ValidationError

    from openrag.api.app import create_app

    cfg_file = tmp_path / "openrag.yaml"
    src = "  - {type: files, name: docs, options: {path: /tmp}, access: {public: true}}\n"
    cfg_file.write_text("sources:\n" + src + src)
    with pytest.raises(ValidationError, match="docs"):
        load_config(cfg_file)
    monkeypatch.setenv("OPENRAG_CONFIG", str(cfg_file))
    with pytest.raises(ValidationError, match="docs"):
        create_app()
