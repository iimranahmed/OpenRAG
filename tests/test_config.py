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


# --- Spec 016 (#7): Jira source settings, checked when the configuration loads

JIRA_OPTIONS = {"url": "https://acme.atlassian.net/", "projects": ["PAY", "CORE"]}
JIRA_AUTH = {"type": "api_token", "email": "bot@acme.test", "secret_ref": "JIRA_TOKEN"}


def _jira(**overrides: object) -> object:
    from openrag.core.config import SourceConfig

    data: dict[str, object] = {
        "type": "jira",
        "name": "payments-jira",
        "options": dict(JIRA_OPTIONS),
        "auth": dict(JIRA_AUTH),
    }
    data.update(overrides)
    return SourceConfig.model_validate(data)


def test_a_valid_jira_source_loads_and_is_normalised() -> None:
    from openrag.core.config import JiraOptions

    source = _jira(options={**JIRA_OPTIONS, "logged_in_group": " staff "})
    options = JiraOptions.model_validate(source.options)  # type: ignore[attr-defined]
    assert options.url == "https://acme.atlassian.net"
    assert options.projects == ["PAY", "CORE"]
    assert options.logged_in_group == "staff"
    assert JiraOptions.model_validate(JIRA_OPTIONS).logged_in_group is None


@pytest.mark.parametrize(
    ("options", "auth", "message"),
    [
        ({"projects": ["PAY"]}, JIRA_AUTH, r"options\.url: Field required"),
        ({**JIRA_OPTIONS, "url": "http://acme.atlassian.net"}, JIRA_AUTH, "must be an https://"),
        ({**JIRA_OPTIONS, "url": "https://acme.atlassian.net/jira"}, JIRA_AUTH, "no path"),
        ({**JIRA_OPTIONS, "url": "https://acme.atlassian.net?x=1"}, JIRA_AUTH, "no path"),
        ({**JIRA_OPTIONS, "projects": []}, JIRA_AUTH, "list at least one Jira project key"),
        ({"url": JIRA_OPTIONS["url"]}, JIRA_AUTH, "list at least one Jira project key"),
        ({**JIRA_OPTIONS, "projects": ["pay"]}, JIRA_AUTH, r"'pay' is not a Jira project key"),
        ({**JIRA_OPTIONS, "projects": ["PAY", "PAY"]}, JIRA_AUTH, "PAY is listed twice"),
        (
            {**JIRA_OPTIONS, "logged_in_group": "  "},
            JIRA_AUTH,
            "logged_in_group: must not be empty",
        ),
        ({**JIRA_OPTIONS, "typo": 1}, JIRA_AUTH, r"options\.typo: Extra inputs"),
        (JIRA_OPTIONS, {}, r"auth\.type: only api_token is supported"),
        (JIRA_OPTIONS, {**JIRA_AUTH, "type": "oauth"}, r"auth\.type: only api_token is supported"),
        (JIRA_OPTIONS, {**JIRA_AUTH, "email": "bot"}, r"auth\.email: .*email address"),
        (
            JIRA_OPTIONS,
            {"type": "api_token", "email": "b@x.y"},
            r"auth\.secret_ref: Field required",
        ),
        (JIRA_OPTIONS, {**JIRA_AUTH, "secret_ref": "my token"}, r"auth\.secret_ref: .*variable"),
        (JIRA_OPTIONS, {**JIRA_AUTH, "token": "x"}, r"auth\.token: Extra inputs"),
    ],
)
def test_jira_settings_errors_name_the_source(
    options: dict[str, object], auth: dict[str, object], message: str
) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match=rf"Source 'payments-jira'.*{message}"):
        _jira(options=options, auth=auth)


@pytest.mark.parametrize(
    "url",
    [
        "https://bot%40acme.test:s3cr3t-token@acme.atlassian.net",
        "https://s3cr3t-token@acme.atlassian.net",
        "https://:s3cr3t-token@acme.atlassian.net",
    ],
)
def test_jira_url_with_credentials_is_refused_without_echoing_them(url: str) -> None:
    """Security review 7: credentials in the URL would be published in every document
    URL and error. Refuse them, and never repeat them in the error."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="must not contain a user name or password") as exc:
        _jira(options={**JIRA_OPTIONS, "url": url})
    assert "s3cr3t" not in str(exc.value)


def test_jira_sources_still_refuse_access_settings() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match=r"Source 'payments-jira' \(jira\).*not supported"):
        _jira(access={"public": True})


def test_jira_token_is_not_read_when_the_config_loads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JIRA_TOKEN", raising=False)
    _jira()  # the variable is checked when the source syncs (contracts/sync.md)
