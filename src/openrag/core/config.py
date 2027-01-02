"""Loads openrag.yaml, expanding ${VAR} references from the environment."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import yaml
from dotenv import dotenv_values
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from openrag.core.models import ACL, SourceType

_ENV_REF = re.compile(r"\$\{([A-Z0-9_]+)\}")


class ModelConfig(BaseModel):
    provider: str
    model: str
    temperature: float = 0.1
    batch_size: int = 64


class EmbeddingConfig(ModelConfig):
    provider: str = "hash"  # hash (offline, dev only) | openai (any OpenAI-compatible API)
    model: str = "hash"
    dimensions: int = 256
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "OPENAI_API_KEY"
    send_dimensions: bool = True  # set false for models/servers that reject `dimensions`


class LLMConfig(ModelConfig):
    """The language model that writes answers (spec 003, data-model.md ModelConfig)."""

    provider: Literal["anthropic", "openai"] = "anthropic"  # openai = any OpenAI-compatible API
    model: str = "claude-sonnet-5-5"
    max_tokens: int = Field(default=4096, ge=1)
    timeout_seconds: float = Field(default=30.0, gt=0)
    max_retries: int = Field(default=1, ge=0)
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"  # Anthropic only
    fallbacks: bool = True  # Anthropic only: server-side refusal fallbacks
    # temperature (inherited) is sent to OpenAI-compatible endpoints only.
    base_url: str = "https://api.openai.com/v1"  # OpenAI-compatible only
    api_key_env: str = "OPENAI_API_KEY"  # OpenAI-compatible only; "" for keyless local servers
    # OpenAI-compatible only: newer OpenAI reasoning models want max_completion_tokens and
    # reject temperature; Ollama and vLLM use max_tokens (review of #31).
    token_param: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    send_temperature: bool = True


class GenerationConfig(BaseModel):
    """How many retrieved passages may be sent to the model."""

    max_passages: int = Field(default=8, ge=1)
    max_context_chars: int = Field(default=24_000, ge=1_000)


class StoreConfig(BaseModel):
    type: str
    url: str = ""
    enabled: bool = True
    table: str = "openrag_chunks"
    # Postgres text search config for keyword_store type "postgres", e.g. english, simple.
    text_search_config: str = "english"


class RetrievalConfig(BaseModel):
    top_k: int = 50
    rerank_top_k: int = 8
    fusion: str = "rrf"
    query_expansion: list[str] = Field(default_factory=list)


class AccessConfig(BaseModel):
    """Who may see a source's content, for sources without permissions of their own.

    Maps one-to-one to ``ACL`` (see ADR 0002 and specs/001-connector-acl/data-model.md).
    """

    model_config = ConfigDict(extra="forbid")

    public: StrictBool = False  # a security flag: only real booleans, never "yes" or 1
    users: set[str] = Field(default_factory=set)
    groups: set[str] = Field(default_factory=set)

    @field_validator("users", "groups", mode="after")
    @classmethod
    def _clean_names(cls, names: set[str]) -> set[str]:
        cleaned = {n.strip() for n in names}
        if "" in cleaned:
            raise ValueError("names must not be empty")
        return cleaned

    def grants_anyone(self) -> bool:
        return self.public or bool(self.users) or bool(self.groups)

    def to_acl(self) -> ACL:
        return ACL(public=self.public, users=set(self.users), groups=set(self.groups))

    def fingerprint(self) -> str:
        """Short, order-independent hash of the settings; changes when any of them does."""
        canonical = json.dumps(
            {"public": self.public, "users": sorted(self.users), "groups": sorted(self.groups)},
            sort_keys=True,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()[:12]


_JIRA_PROJECT_KEY = re.compile(r"^[A-Z][A-Z0-9_]+$")
_ENV_VAR_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class JiraOptions(BaseModel):
    """`options` of a `type: jira` source (spec 016, data-model.md JiraOptions)."""

    model_config = ConfigDict(extra="forbid")

    url: str
    projects: list[str] = Field(default_factory=list, validate_default=True)
    logged_in_group: str | None = None

    @field_validator("url")
    @classmethod
    def _site_url(cls, url: str) -> str:
        parts = urlsplit(url.strip())
        if "@" in parts.netloc:  # user:token@host: would be published in every URL
            raise ValueError(
                "must not contain a user name or password; put the account in auth.email "
                "and the token in the variable auth.secret_ref names"
            )
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
        ):
            raise ValueError(
                "must be an https:// site URL with no path, e.g. https://your-domain.atlassian.net"
            )
        return f"https://{parts.netloc}"

    @field_validator("projects")
    @classmethod
    def _project_keys(cls, keys: list[str]) -> list[str]:
        if not keys:
            raise ValueError("list at least one Jira project key")
        for key in keys:
            if not _JIRA_PROJECT_KEY.match(key):
                raise ValueError(f"'{key}' is not a Jira project key (e.g. PAY)")
        repeated = sorted(k for k, n in Counter(keys).items() if n > 1)
        if repeated:
            raise ValueError(f"{', '.join(repeated)} is listed twice")
        return keys

    @field_validator("logged_in_group")
    @classmethod
    def _group_name(cls, name: str | None) -> str | None:
        if name is not None and not name.strip():
            raise ValueError("must not be empty")
        return name.strip() if name is not None else None


class JiraAuth(BaseModel):
    """`auth` of a `type: jira` source: Jira Cloud email + API token from the environment."""

    model_config = ConfigDict(extra="forbid")

    type: str = Field(default="", validate_default=True)
    email: str
    secret_ref: str

    @field_validator("type")
    @classmethod
    def _api_token_only(cls, kind: str) -> str:
        if kind != "api_token":
            raise ValueError("only api_token is supported (Jira Cloud)")
        return kind

    @field_validator("email")
    @classmethod
    def _email(cls, email: str) -> str:
        if "@" not in email.strip():
            raise ValueError("must be the Jira account's email address")
        return email.strip()

    @field_validator("secret_ref")
    @classmethod
    def _env_var(cls, name: str) -> str:
        if not _ENV_VAR_NAME.match(name):
            raise ValueError("must name the environment variable that holds the API token")
        return name


def _field_errors(prefix: str, exc: ValidationError) -> list[str]:
    return [
        f"{'.'.join([prefix, *(str(p) for p in e['loc'])])}: "
        f"{e['msg'].removeprefix('Value error, ')}"
        for e in exc.errors()
    ]


# Sources whose system has no permission model, so access comes from configuration.
CONFIGURED_ACCESS_SOURCES = frozenset({SourceType.FILES, SourceType.GIT})


class SourceConfig(BaseModel):
    type: SourceType
    name: str
    options: dict[str, Any] = Field(default_factory=dict)
    auth: dict[str, Any] = Field(default_factory=dict)
    sync: dict[str, Any] = Field(default_factory=dict)
    access: AccessConfig | None = None

    @model_validator(mode="wrap")
    @classmethod
    def _name_the_source_in_errors(cls, data: Any, handler: ValidatorFunctionWrapHandler) -> Any:
        """Prefix field errors (e.g. a malformed `access` block) with the source's name."""
        try:
            return handler(data)
        except ValidationError as exc:
            name = data.get("name") if isinstance(data, Mapping) else getattr(data, "name", None)
            if name is None:
                raise
            details = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'source'}: {e['msg']}"
                for e in exc.errors()
            )
            raise ValueError(f"Source '{name}': {details}") from None

    @model_validator(mode="after")
    def _check_access(self) -> SourceConfig:
        """Fail closed: files/git sources must say who can see them (spec 001, ADR 0008)."""
        label = f"Source '{self.name}' ({self.type})"
        if self.type in CONFIGURED_ACCESS_SOURCES:
            if self.access is None:
                raise ValueError(
                    f'{label} has no access settings. Add "access: {{public: true}}" '
                    'or list users/groups, e.g. "access: {groups: [eng]}".'
                )
            if not self.access.grants_anyone():
                raise ValueError(
                    f"{label}: access grants no one. Set public: true or list users/groups."
                )
        elif self.access is not None:
            raise ValueError(
                f"{label}: access settings are not supported; "
                "permissions come from the source system."
            )
        return self

    @model_validator(mode="after")
    def _check_jira(self) -> SourceConfig:
        """Jira settings are checked when the configuration loads (spec 016, FR-002)."""
        if self.type != SourceType.JIRA:
            return self
        problems: list[str] = []
        try:
            options = JiraOptions.model_validate(self.options)
        except ValidationError as exc:
            problems += _field_errors("options", exc)
        else:
            self.options = options.model_dump(exclude_none=True)
        try:
            JiraAuth.model_validate(self.auth)
        except ValidationError as exc:
            problems += _field_errors("auth", exc)
        if problems:
            raise ValueError(f"Source '{self.name}': " + "; ".join(problems))
        return self


class OpenRAGConfig(BaseModel):
    llm: LLMConfig = LLMConfig()
    generation: GenerationConfig = GenerationConfig()
    embeddings: EmbeddingConfig = EmbeddingConfig()
    reranker: ModelConfig | None = None
    vector_store: StoreConfig = StoreConfig(type="memory")
    keyword_store: StoreConfig = StoreConfig(type="memory")
    graph_store: StoreConfig = StoreConfig(type="neo4j", enabled=False)
    retrieval: RetrievalConfig = RetrievalConfig()
    sources: list[SourceConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_source_names(self) -> OpenRAGConfig:
        """Names key sync cursors, the sync endpoint and chunk ids (spec 004, #25)."""
        counts = Counter(s.name for s in self.sources)
        duplicates = [name for name, n in counts.items() if n > 1]
        if duplicates:
            raise ValueError(
                f"Duplicate source names: {', '.join(sorted(duplicates))} "
                "(each name must be unique)"
            )
        return self


class ConfigFileError(Exception):
    """The configuration file the operator asked for is missing or unreadable (spec 004)."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPENRAG_", env_file=".env", extra="ignore")

    config: Path = Path("openrag.yaml")
    log_level: str = "INFO"


def _expand_env(value: Any, env: Mapping[str, str | None]) -> Any:
    if isinstance(value, str):
        return _ENV_REF.sub(lambda m: env.get(m.group(1)) or "", value)
    if isinstance(value, dict):
        return {k: _expand_env(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v, env) for v in value]
    return value


def load_config(path: Path | str | None = None) -> OpenRAGConfig:
    """Load config from path (default: $OPENRAG_CONFIG or openrag.yaml); defaults if absent.

    ${VAR} references are filled from the environment, then from ./.env in the working
    directory; real environment variables take precedence.
    """
    # Explicit: passed in, or OPENRAG_CONFIG set (environment or .env). A missing explicit
    # file is an error; only the implicit default may be absent (spec 004, #21).
    if path:
        path, explicit = Path(path), True
    else:
        settings = Settings()
        path, explicit = settings.config, "config" in settings.model_fields_set
        if explicit and str(path) in ("", "."):  # OPENRAG_CONFIG= left empty: treat as unset
            path, explicit = Path("openrag.yaml"), False
    if not path.is_file():
        if explicit or path.exists():
            raise ConfigFileError(
                f"Configuration file not found: {path} (resolved: {path.resolve()})"
            )
        return OpenRAGConfig()
    try:
        text = path.read_text()
    except OSError as exc:
        raise ConfigFileError(
            f"Configuration file can't be read: {path} ({exc.strerror or exc})"
        ) from None
    raw = yaml.safe_load(text) or {}
    # ./.env fills in variables that aren't set in the real environment. It is read,
    # not loaded: os.environ is left untouched.
    env = {**dotenv_values(Path.cwd() / ".env"), **os.environ}
    return OpenRAGConfig.model_validate(_expand_env(raw, env))
