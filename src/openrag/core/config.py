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


_ALLOWED_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"}
)
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})


def _check_provider_url(url: str) -> str:
    """HTTPS only, except a local test provider on localhost (research R2)."""
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.hostname:
        return url
    if parsed.scheme == "http" and parsed.hostname in _LOCAL_HOSTS:
        return url
    raise ValueError("must be an https:// URL (http:// only for localhost or 127.0.0.1)")


class OIDCConfig(BaseModel):
    """How to verify tokens from an OpenID Connect provider (spec 017, data-model.md)."""

    model_config = ConfigDict(extra="forbid")

    issuer: str
    audience: str = Field(min_length=1)
    jwks_url: str | None = None
    user_claim: str = Field(default="email", min_length=1)
    verified_claim: str | None = "email_verified"
    groups_claim: str = Field(default="groups", min_length=1)
    algorithms: list[str] = Field(default_factory=lambda: ["RS256", "PS256", "ES256"])
    leeway_seconds: int = Field(default=60, ge=0, le=300)
    cache_seconds: int = Field(default=3600, ge=60)
    refresh_min_seconds: int = Field(default=60, ge=10)

    @field_validator("issuer", "jwks_url")
    @classmethod
    def _provider_url(cls, url: str | None) -> str | None:
        return None if url is None else _check_provider_url(url)

    @field_validator("audience")
    @classmethod
    def _audience_not_blank(cls, audience: str) -> str:
        if not audience.strip():
            raise ValueError("must not be empty")
        return audience

    @field_validator("algorithms")
    @classmethod
    def _asymmetric_only(cls, algorithms: list[str]) -> list[str]:
        if not algorithms:
            raise ValueError("list at least one algorithm")
        refused = [a for a in algorithms if a not in _ALLOWED_ALGORITHMS]
        if refused:
            raise ValueError(
                f"not allowed: {', '.join(refused)} (use RS*, PS* or ES*; "
                "'none' and HS* are never accepted)"
            )
        return algorithms

    @model_validator(mode="after")
    def _verified_claim_rule(self) -> OIDCConfig:
        if self.verified_claim is None and self.user_claim == "email":
            raise ValueError(
                "verified_claim: null is only allowed with a user_claim other than email "
                "(an unverified email claim lets callers impersonate others)"
            )
        return self


class ClientCredential(BaseModel):
    """An application that calls the API with its own secret (spec 017, data-model.md)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    secret_ref: str = Field(min_length=1)
    groups: set[str] = Field(default_factory=set)
    admin: StrictBool = False


class AuthConfig(BaseModel):
    """Who may call the API and how callers prove it (spec 017, data-model.md)."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["dev", "secured"]
    oidc: OIDCConfig | None = None
    clients: list[ClientCredential] = Field(default_factory=list)
    admin_group: str | None = Field(default=None, min_length=1)
    group_map: dict[str, list[str]] = Field(default_factory=dict)

    @field_validator("group_map", mode="before")
    @classmethod
    def _group_map_lists(cls, value: Any) -> Any:
        if isinstance(value, Mapping):
            return {k: [v] if isinstance(v, str) else v for k, v in value.items()}
        return value

    @field_validator("group_map", mode="after")
    @classmethod
    def _group_map_names(cls, value: dict[str, list[str]]) -> dict[str, list[str]]:
        for key, targets in value.items():
            if not key.strip() or not targets or any(not t.strip() for t in targets):
                raise ValueError("group names and their targets must not be empty")
        return value

    @model_validator(mode="after")
    def _mode_rules(self) -> AuthConfig:
        if self.mode == "dev":
            present = [
                f"auth.{name}"
                for name, value in (
                    ("oidc", self.oidc),
                    ("clients", self.clients),
                    ("admin_group", self.admin_group),
                    ("group_map", self.group_map),
                )
                if value
            ]
            if present:
                raise ValueError(
                    f"auth.mode: dev does not use {', '.join(present)}; "
                    "set auth.mode: secured or remove them"
                )
        elif self.oidc is None and not self.clients:
            raise ValueError("auth.mode: secured needs auth.oidc, auth.clients, or both")
        names = Counter(c.name for c in self.clients)
        duplicates = sorted(n for n, count in names.items() if count > 1)
        if duplicates:
            raise ValueError(f"Duplicate client names in auth.clients: {', '.join(duplicates)}")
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
    # Required to build the API (spec 017 R7); optional here so the CLI keeps working.
    auth: AuthConfig | None = None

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
