"""Loads openrag.yaml, expanding ${VAR} references from the environment."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from dotenv import find_dotenv, load_dotenv
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from openrag.core.models import SourceType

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


class SourceConfig(BaseModel):
    type: SourceType
    name: str
    options: dict[str, Any] = Field(default_factory=dict)
    auth: dict[str, Any] = Field(default_factory=dict)
    sync: dict[str, Any] = Field(default_factory=dict)


class OpenRAGConfig(BaseModel):
    llm: ModelConfig = ModelConfig(provider="anthropic", model="claude-sonnet-5-5")
    embeddings: EmbeddingConfig = EmbeddingConfig()
    reranker: ModelConfig | None = None
    vector_store: StoreConfig = StoreConfig(type="memory")
    keyword_store: StoreConfig = StoreConfig(type="memory")
    graph_store: StoreConfig = StoreConfig(type="neo4j", enabled=False)
    retrieval: RetrievalConfig = RetrievalConfig()
    sources: list[SourceConfig] = Field(default_factory=list)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPENRAG_", env_file=".env", extra="ignore")

    config: Path = Path("openrag.yaml")
    log_level: str = "INFO"


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_REF.sub(lambda m: os.environ.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def load_config(path: Path | str | None = None) -> OpenRAGConfig:
    """Load config from path (default: $OPENRAG_CONFIG or openrag.yaml); defaults if absent.

    Variables from the nearest .env at or above the working directory are loaded first;
    real environment variables take precedence.
    """
    # Search from the working directory, not from this module's install location.
    load_dotenv(find_dotenv(usecwd=True), override=False)
    path = Path(path) if path else Settings().config
    if not path.exists():
        return OpenRAGConfig()
    raw = yaml.safe_load(path.read_text()) or {}
    return OpenRAGConfig.model_validate(_expand_env(raw))
