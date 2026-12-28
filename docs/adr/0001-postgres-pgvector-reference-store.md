# 0001. Use PostgreSQL + pgvector as the reference store

- **Status:** Accepted
- **Date:** 2026-12-27
- **Related:** [PR #1](https://github.com/iimranahmed/OpenRAG/pull/1), [ADR 0004](0004-postgres-full-text-search-with-trigger.md)

## Context

OpenRAG needs a durable store for chunks: text, metadata, permissions and an embedding
per chunk, with fast nearest-neighbour search and filtering by permissions. The project
should be easy to run locally and in small deployments, and must not tie users to one
vendor. Dedicated vector databases exist, but each adds a service to operate, and
permission filtering then has to be kept in step across systems.

## Decision

We will use PostgreSQL with the pgvector extension as the reference chunk store
(`PgVectorStore`): one table, one row per chunk, an HNSW index with cosine distance on
the embedding, and the permission columns (`acl_public`, `acl_users`, `acl_groups`) on
the same row. Other stores stay possible behind the `ChunkStore` / `Searcher` protocols
in `core/interfaces.py`, chosen in `openrag.yaml`. An in-memory store exists for tests
and quick local runs.

## Consequences

- One familiar service to run (`make up` starts it); backups, access control and
  tooling are standard Postgres.
- Text, metadata, permissions and vectors are written in one statement, so they can't
  drift apart, and keyword search can live on the same rows (ADR 0004).
- HNSW applies SQL filters *after* the index scan, so heavily filtered queries can
  return fewer than `top_k` rows. Mitigated with `hnsw.ef_search` (default 100) and,
  on pgvector ≥ 0.8, iterative scans (`hnsw.iterative_scan = relaxed_order`).
- Very large corpora (hundreds of millions of vectors) may outgrow a single Postgres;
  the protocols leave room for another store then.
- The embedding size is fixed per table; changing embedding model means a rebuild
  (ADR 0005).

## Alternatives considered

- **Dedicated vector database (Qdrant, Weaviate, Milvus, Pinecone):** strong vector
  features, but another service, and permissions and keyword search would be split
  across systems.
- **OpenSearch / Elasticsearch for everything:** good keyword search with vectors, but
  heavier to run; kept as an optional profile in Docker Compose, not the default.
