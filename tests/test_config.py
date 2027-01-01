import os
from pathlib import Path

import pytest

from openrag.core.config import load_config

# --- Spec 004 US2 (#21): explicit vs implicit configuration location


def test_explicit_missing_file_is_an_error(tmp_path: Path) -> None:
    from openrag.core.config import ConfigFileError

    with pytest.raises(ConfigFileError, match="not found: .*nope.yaml"):
        load_config(tmp_path / "nope.yaml")
    with pytest.raises(ConfigFileError, match="not found"):
        load_config(tmp_path)  # a directory, not a file


def test_explicit_relative_path_shows_given_and_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openrag.core.config import ConfigFileError

    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigFileError) as exc:
        load_config("conf/typo.yml")
    assert "conf/typo.yml" in str(exc.value) and str(tmp_path) in str(exc.value)


@pytest.mark.parametrize("where", ["environment", "dotenv"])
def test_openrag_config_pointing_nowhere_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    from openrag.core.config import ConfigFileError

    monkeypatch.delenv("OPENRAG_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    missing = tmp_path / "etc" / "openrag.yml"
    if where == "environment":
        monkeypatch.setenv("OPENRAG_CONFIG", str(missing))
    else:
        (tmp_path / ".env").write_text(f"OPENRAG_CONFIG={missing}\n")
    with pytest.raises(ConfigFileError, match="openrag.yml"):
        load_config()


def test_implicit_default_missing_gives_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENRAG_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)  # no openrag.yaml, no .env here
    assert load_config().sources == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
@pytest.mark.parametrize("explicit", [True, False])
def test_unreadable_config_file_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, explicit: bool
) -> None:
    from openrag.core.config import ConfigFileError

    monkeypatch.delenv("OPENRAG_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "openrag.yaml"
    cfg.write_text("sources: []\n")
    cfg.chmod(0)
    try:
        with pytest.raises(ConfigFileError, match="can't be read"):
            load_config(cfg if explicit else None)
    finally:
        cfg.chmod(0o644)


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
    cfg = load_config(Path(__file__).parent.parent / "openrag.yaml.example")
    assert cfg.sources
    assert cfg.auth is not None and cfg.auth.mode == "dev"  # spec 017: starts as before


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


def test_empty_openrag_config_means_unset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of #33: OPENRAG_CONFIG= (empty) is a copy-paste accident, not a path to '.'."""
    monkeypatch.chdir(tmp_path)  # no openrag.yaml here
    monkeypatch.setenv("OPENRAG_CONFIG", "")
    assert load_config().sources == []
    (tmp_path / "openrag.yaml").write_text(
        "sources:\n  - {type: files, name: d, options: {path: /tmp}, access: {public: true}}\n"
    )
    assert [s.name for s in load_config().sources] == ["d"]  # the default file is used


def test_llm_settings_defaults_and_limits() -> None:
    from pydantic import ValidationError

    from openrag.core.config import GenerationConfig, LLMConfig, OpenRAGConfig

    llm = OpenRAGConfig().llm
    assert isinstance(llm, LLMConfig)
    assert (llm.provider, llm.model) == ("anthropic", "claude-sonnet-5-5")
    assert (llm.max_tokens, llm.timeout_seconds, llm.max_retries) == (4096, 30, 1)
    assert (llm.effort, llm.fallbacks) == ("medium", True)
    assert (llm.base_url, llm.api_key_env) == ("https://api.openai.com/v1", "OPENAI_API_KEY")
    for bad in ({"effort": "extreme"}, {"provider": "cohere"}, {"max_tokens": 0}):
        with pytest.raises(ValidationError):
            LLMConfig(**{"provider": "anthropic", "model": "m", **bad})  # type: ignore[arg-type]
    gen = OpenRAGConfig().generation
    assert isinstance(gen, GenerationConfig)
    assert (gen.max_passages, gen.max_context_chars) == (8, 24000)
    for bad_gen in ({"max_passages": 0}, {"max_context_chars": 999}):
        with pytest.raises(ValidationError):
            GenerationConfig(**bad_gen)  # type: ignore[arg-type]
