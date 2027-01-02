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
    # Spec 014: a local model server (Ollama) by default, keyless.
    assert (llm.provider, llm.model) == ("openai", "llama3.1:8b")
    assert (llm.max_tokens, llm.timeout_seconds, llm.max_retries) == (4096, 300, 1)
    assert (llm.effort, llm.fallbacks) == ("medium", True)
    assert (llm.base_url, llm.api_key_env) == ("http://localhost:11434/v1", "")
    for bad in ({"effort": "extreme"}, {"provider": "cohere"}, {"max_tokens": 0}):
        with pytest.raises(ValidationError):
            LLMConfig(**{"provider": "anthropic", "model": "m", **bad})  # type: ignore[arg-type]
    gen = OpenRAGConfig().generation
    assert isinstance(gen, GenerationConfig)
    assert (gen.max_passages, gen.max_context_chars) == (8, 24000)
    for bad_gen in ({"max_passages": 0}, {"max_context_chars": 999}):
        with pytest.raises(ValidationError):
            GenerationConfig(**bad_gen)  # type: ignore[arg-type]


# --- Spec 014 US1 (#32): local-first defaults

LOCAL = "http://localhost:11434/v1"
EXAMPLE = Path(__file__).resolve().parents[1] / "openrag.yaml.example"


def test_embedding_defaults_are_the_local_model() -> None:
    from openrag.core.config import OpenRAGConfig

    emb = OpenRAGConfig().embeddings
    assert (emb.provider, emb.model, emb.dimensions) == ("openai", "nomic-embed-text", 768)
    assert (emb.base_url, emb.api_key_env) == (LOCAL, "")
    assert emb.send_dimensions is False
    assert emb.timeout_seconds == 120


def test_defaults_follow_the_provider_written_in_the_file() -> None:
    from openrag.core.config import EmbeddingConfig, LLMConfig

    assert LLMConfig(provider="anthropic").model == "claude-sonnet-5-5"
    # Claude's window is large, so existing Claude configs with a big max_tokens still load.
    assert LLMConfig(provider="anthropic", max_tokens=32_000).context_tokens == 200_000
    assert LLMConfig(provider="openai").model == "llama3.1:8b"
    hashed = EmbeddingConfig(provider="hash")
    assert (hashed.model, hashed.dimensions) == ("hash", 256)
    # Explicit values always win (FR-005).
    assert LLMConfig(provider="anthropic", model="claude-opus-5-6").model == "claude-opus-5-6"
    assert EmbeddingConfig(provider="hash", dimensions=64).dimensions == 64
    hosted = EmbeddingConfig(
        provider="openai",
        model="text-embedding-3-small",
        dimensions=1536,
        base_url="https://api.openai.com/v1",
        api_key_env="OPENAI_API_KEY",
        send_dimensions=True,
    )
    assert (hosted.base_url, hosted.api_key_env, hosted.send_dimensions) == (
        "https://api.openai.com/v1",
        "OPENAI_API_KEY",
        True,
    )


def test_empty_base_url_means_the_local_default() -> None:
    from openrag.core.config import EmbeddingConfig, LLMConfig

    assert LLMConfig(base_url="").base_url == LOCAL
    assert EmbeddingConfig(base_url="").base_url == LOCAL


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "openrag.yaml"
    path.write_text(text)
    return path


def test_unset_ollama_base_url_falls_back_and_set_one_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    cfg_file = _write(
        tmp_path,
        "llm: {base_url: '${OLLAMA_BASE_URL}'}\nembeddings: {base_url: '${OLLAMA_BASE_URL}'}\n",
    )
    cfg = load_config(cfg_file)
    assert (cfg.llm.base_url, cfg.embeddings.base_url) == (LOCAL, LOCAL)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434/v1")
    cfg = load_config(cfg_file)
    assert cfg.llm.base_url == cfg.embeddings.base_url == "http://host.docker.internal:11434/v1"


@pytest.mark.parametrize("ollama_url", [None, "http://host.docker.internal:11434/v1"])
def test_example_file_resolves_to_the_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ollama_url: str | None
) -> None:
    from openrag.core.config import OpenRAGConfig

    monkeypatch.chdir(tmp_path)  # no .env here
    if ollama_url is None:
        monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_BASE_URL", ollama_url)
    cfg, default = load_config(EXAMPLE), OpenRAGConfig()
    expected_url = ollama_url or LOCAL
    for got, want in ((cfg.llm, default.llm), (cfg.embeddings, default.embeddings)):
        assert got.model_dump(exclude={"base_url"}) == want.model_dump(exclude={"base_url"})
        assert got.base_url == expected_url


# --- Spec 014 US2 (#32): the model's context window


def test_context_tokens_default_and_validation() -> None:
    from pydantic import ValidationError

    from openrag.core.config import PROMPT_ALLOWANCE_TOKENS, LLMConfig

    assert LLMConfig().context_tokens == 16384
    # Room for the answer, the prompt's own text and at least a few passages is required.
    with pytest.raises(ValidationError, match=r"llm.context_tokens .* llm.max_tokens"):
        LLMConfig(context_tokens=4096, max_tokens=4096)
    with pytest.raises(ValidationError, match="llm.context_tokens"):
        LLMConfig(context_tokens=4096 + PROMPT_ALLOWANCE_TOKENS, max_tokens=4096)
    assert LLMConfig(context_tokens=8192, max_tokens=1024).context_tokens == 8192


# --- Spec 014 US3 (#32): opting in to Claude or a hosted embedding model


def _commented_block(section: str, marker: str) -> dict[str, object]:
    """The commented-out settings after ``marker`` in one section of the example file,
    uncommented: what a user gets by deleting the ``# `` in front of them."""
    import yaml

    text = EXAMPLE.read_text()
    body = text[text.index(f"\n{section}:\n") :]
    body = body[body.index(marker) :].split("\n\n", 1)[0]
    lines = [line.strip()[2:] for line in body.splitlines()[1:] if line.strip().startswith("# ")]
    settings = [line for line in lines if line.split(":", 1)[0].isidentifier() and ": " in line]
    return dict(yaml.safe_load("\n".join(settings)))


def test_example_claude_block_loads_as_claude() -> None:
    from openrag.core.config import LLMConfig
    from openrag.generation.factory import build_llm
    from openrag.generation.llm_anthropic import AnthropicLLM

    llm = LLMConfig(**_commented_block("llm", "# Claude instead"))  # type: ignore[arg-type]
    assert (llm.provider, llm.model) == ("anthropic", "claude-sonnet-5-5")
    assert llm.context_tokens == 200_000
    assert isinstance(build_llm(llm), AnthropicLLM)


def test_example_hosted_embeddings_block_loads() -> None:
    from openrag.core.config import EmbeddingConfig

    emb = EmbeddingConfig(**_commented_block("embeddings", "# A hosted model instead"))  # type: ignore[arg-type]
    assert (emb.provider, emb.model, emb.dimensions) == ("openai", "text-embedding-3-small", 1536)
    assert (emb.base_url, emb.api_key_env) == ("https://api.openai.com/v1", "OPENAI_API_KEY")
    assert emb.send_dimensions is True
