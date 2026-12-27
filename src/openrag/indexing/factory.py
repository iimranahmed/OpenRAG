"""Builds the embedder and chunk stores described by openrag.yaml."""

from __future__ import annotations

import os

from openrag.core.config import EmbeddingConfig, OpenRAGConfig
from openrag.core.interfaces import ChunkStore, Embedder
from openrag.embeddings import HashEmbedder, OpenAICompatibleEmbedder
from openrag.indexing.memory import InMemoryKeywordStore
from openrag.indexing.vector_memory import InMemoryVectorStore


def build_embedder(config: EmbeddingConfig) -> Embedder:
    if config.provider == "hash":
        return HashEmbedder(config.dimensions)
    if config.provider == "openai":
        return OpenAICompatibleEmbedder(
            model=config.model,
            dimensions=config.dimensions,
            api_key=os.environ.get(config.api_key_env, ""),
            base_url=config.base_url,
            batch_size=config.batch_size,
            send_dimensions=config.send_dimensions,
        )
    raise ValueError(f"Unknown embeddings provider '{config.provider}'")


def build_stores(config: OpenRAGConfig, embedder: Embedder | None = None) -> list[ChunkStore]:
    """Stores to write to and search. Call open() on any that have it before use."""
    embedder = embedder or build_embedder(config.embeddings)
    stores: list[ChunkStore] = []

    ks = config.keyword_store
    if ks.enabled:
        if ks.type != "memory":
            raise NotImplementedError(f"keyword_store type '{ks.type}' is not implemented yet")
        stores.append(InMemoryKeywordStore())

    vs = config.vector_store
    if vs.enabled:
        if vs.type == "memory":
            stores.append(InMemoryVectorStore(embedder))
        elif vs.type == "pgvector":
            from openrag.indexing.pgvector import PgVectorStore

            if not vs.url:
                raise ValueError("vector_store.url is required for pgvector")
            stores.append(PgVectorStore(vs.url, embedder, table=vs.table))
        else:
            raise NotImplementedError(f"vector_store type '{vs.type}' is not implemented yet")

    return stores
