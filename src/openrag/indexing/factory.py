"""Builds the embedder, chunk stores and searchers described by openrag.yaml."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from openrag.core.config import EmbeddingConfig, OpenRAGConfig
from openrag.core.interfaces import ChunkStore, Embedder, Searcher
from openrag.embeddings import HashEmbedder, OpenAICompatibleEmbedder
from openrag.indexing.memory import InMemoryKeywordStore
from openrag.indexing.vector_memory import InMemoryVectorStore


@dataclass
class Index:
    """``writers`` receive ingested chunks; ``searchers`` are queried and fused.

    They differ when one store serves several kinds of search, e.g. a Postgres table that
    has both a vector index and a full-text index: written once, searched twice.
    Call ``open()`` on writers that have it before use, and ``close()`` after.
    """

    writers: list[ChunkStore] = field(default_factory=list)
    searchers: list[Searcher] = field(default_factory=list)


def build_embedder(config: EmbeddingConfig) -> Embedder:
    if config.provider == "hash":
        return HashEmbedder(config.dimensions)
    if config.provider == "openai":
        return OpenAICompatibleEmbedder(
            provider=config.provider,
            model=config.model,
            dimensions=config.dimensions,
            api_key=os.environ.get(config.api_key_env, ""),
            base_url=config.base_url,
            batch_size=config.batch_size,
            send_dimensions=config.send_dimensions,
        )
    raise ValueError(f"Unknown embeddings provider '{config.provider}'")


def build_index(config: OpenRAGConfig, embedder: Embedder | None = None) -> Index:
    embedder = embedder or build_embedder(config.embeddings)
    index = Index()
    ks, vs = config.keyword_store, config.vector_store

    pg_store = None
    if vs.enabled:
        if vs.type == "memory":
            mem_vector = InMemoryVectorStore(embedder)
            index.writers.append(mem_vector)
            index.searchers.append(mem_vector)
        elif vs.type == "pgvector":
            from openrag.indexing.pgvector import PgVectorStore

            if not vs.url:
                raise ValueError("vector_store.url is required for pgvector")
            # Only check the table's full-text setup when keyword search will use it.
            uses_fts = ks.enabled and ks.type == "postgres"
            pg_store = PgVectorStore(
                vs.url,
                embedder,
                table=vs.table,
                text_search_config=ks.text_search_config,
                keyword_search=uses_fts,
            )
            index.writers.append(pg_store)
            index.searchers.append(pg_store)
        else:
            raise NotImplementedError(f"vector_store type '{vs.type}' is not implemented yet")

    if ks.enabled:
        if ks.type == "memory":
            mem_keyword = InMemoryKeywordStore()
            index.writers.append(mem_keyword)
            index.searchers.append(mem_keyword)
        elif ks.type == "postgres":
            if pg_store is None:
                raise ValueError(
                    "keyword_store type 'postgres' searches the pgvector table, so it needs "
                    "an enabled vector_store of type 'pgvector'"
                )
            index.searchers.append(pg_store.keyword_searcher())
        else:
            raise NotImplementedError(f"keyword_store type '{ks.type}' is not implemented yet")

    return index
