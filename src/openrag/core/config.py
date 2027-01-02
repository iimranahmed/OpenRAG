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


# The local model server (Ollama) used by default (spec 014, ADR 0012).
LOCAL_MODEL_URL = "http://localhost:11434/v1"
# Tokens kept free in the context window for the system prompt, the question and the
# document framing, on top of llm.max_tokens for the answer (spec 014 research R4).
PROMPT_ALLOWANCE_TOKENS = 2048
# At least this many tokens of passages must fit, or llm.context_tokens is too small.
MIN_PASSAGE_TOKENS = 512


def _provider_defaults(
    data: Any, provider_default: str, defaults: Mapping[str, Mapping[str, Any]]
) -> Any:
    """Fill settings the file leaves out with the defaults of the provider it names, and
    treat an empty ``base_url`` (e.g. an unset ``${OLLAMA_BASE_URL}``) as not set.
    Values written in the file always win (spec 014 FR-005)."""
    if not isinstance(data, Mapping):
        return data
    data = dict(data)
    if data.get("base_url") in ("", None):
        data.pop("base_url", None)
    for key, value in defaults.get(data.get("provider", provider_default), {}).items():
        data.setdefault(key, value)
    return data


class EmbeddingConfig(ModelConfig):
    # openai = any OpenAI-compatible API, by default the local Ollama server (spec 014);
    # hash = offline word hashing for tests and offline use (matches words, not meaning).
    provider: str = "openai"
    model: str = "nomic-embed-text"
    dimensions: int = 768
    base_url: str = LOCAL_MODEL_URL
    api_key_env: str = ""  # env var holding the key; "" for keyless local servers
    send_dimensions: bool = False  # nomic-embed-text has a fixed size; true for hosted models
    timeout_seconds: float = Field(default=120.0, gt=0)

    @model_validator(mode="before")
    @classmethod
    def _defaults_for_provider(cls, data: Any) -> Any:
        return _provider_defaults(data, "openai", {"hash": {"model": "hash", "dimensions": 256}})


class LLMConfig(ModelConfig):
    """The language model that writes answers (spec 003, data-model.md ModelConfig)."""

    # openai = any OpenAI-compatible API, by default the local Ollama server (spec 014).
    provider: Literal["anthropic", "openai"] = "openai"
    model: str = "llama3.1:8b"
    max_tokens: int = Field(default=4096, ge=1)
    # The model's context window in tokens. Prompts are sized to fit it, and a reply that
    # shows the server cut the prompt is an error (spec 014). For Ollama, start the server
    # with OLLAMA_CONTEXT_LENGTH at least this large.
    context_tokens: int = Field(default=16384, ge=1)
    # Local models on a CPU take about a minute per answer, plus loading the model on the
    # first request (spec 014); lower it on GPU machines or with hosted models.
    timeout_seconds: float = Field(default=300.0, gt=0)
    max_retries: int = Field(default=1, ge=0)
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"  # Anthropic only
    fallbacks: bool = True  # Anthropic only: server-side refusal fallbacks
    # temperature (inherited) is sent to OpenAI-compatible endpoints only.
    base_url: str = LOCAL_MODEL_URL  # OpenAI-compatible only; "" means this default
    api_key_env: str = ""  # OpenAI-compatible only: env var holding the key; "" = keyless
    # OpenAI-compatible only: newer OpenAI reasoning models want max_completion_tokens and
    # reject temperature; Ollama and vLLM use max_tokens (review of #31).
    token_param: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    send_temperature: bool = True

    @model_validator(mode="before")
    @classmethod
    def _defaults_for_provider(cls, data: Any) -> Any:
        # Claude's context window is far larger than a local model's.
        anthropic = {"model": "claude-sonnet-5-5", "context_tokens": 200_000}
        return _provider_defaults(data, "openai", {"anthropic": anthropic})

    @model_validator(mode="after")
    def _window_fits_the_answer(self) -> LLMConfig:
        needed = self.max_tokens + PROMPT_ALLOWANCE_TOKENS + MIN_PASSAGE_TOKENS
        if self.context_tokens < needed:
            raise ValueError(
                f"llm.context_tokens ({self.context_tokens}) must be at least {needed}: "
                f"llm.max_tokens ({self.max_tokens}) for the answer, plus "
                f"{PROMPT_ALLOWANCE_TOKENS + MIN_PASSAGE_TOKENS} for the question and passages"
            )
        return self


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
