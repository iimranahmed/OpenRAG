# 0004. Keyword search with Postgres full-text search, kept current by a trigger

- **Status:** Accepted
- **Date:** 2026-12-28
- **Related:** [PR #2](https://github.com/iimranahmed/OpenRAG/pull/2), [ADR 0001](0001-postgres-pgvector-reference-store.md), [ADR 0005](0005-check-only-startup-rebuild-by-resync.md), [issue #15](https://github.com/iimranahmed/OpenRAG/issues/15)

## Context

Hybrid retrieval (ADR 0003) needs a keyword searcher. Before this, it was an in-memory
BM25 index, rebuilt on every start and limited to one process. The chunks are already
in Postgres (ADR 0001), with their permissions.

## Decision

We will use Postgres full-text search on the chunk table itself:

- A `tsv tsvector` column, weighted: heading breadcrumb **A**, content **B**, built with
  a configurable text search configuration (`keyword_store.text_search_config`,
  default `english`; `simple` suits code and mixed languages). A GIN index serves it.
- `tsv` is computed by a `BEFORE INSERT OR UPDATE` **trigger**, not by the code that
  writes rows. The configuration a table was built with is recorded in a column
  comment and checked on start.
- Queries OR together the query's lexemes (so natural-language questions match), rank
  with `ts_rank`, and use the same permission `WHERE` clause as vector search
  (ADR 0002). Lexemes are quoted with tsquery's own escaping.

## Consequences

- One write serves both retrievers; keyword results persist across restarts and are
  shared by all API instances, with permissions enforced the same way.
- The trigger keeps `tsv` in step with `content` whatever writes the row (any code
  version, manual SQL). Writes pay the cost of building `tsv`, even when keyword search
  is turned off, so it can be turned on later without a rebuild.
- Changing the stemming language means rebuilding the table (ADR 0005).
- OR-of-lexemes plus `ts_rank` ranks every row that shares a common word before
  `LIMIT`; on very large tables this can get slow
  ([#15](https://github.com/iimranahmed/OpenRAG/issues/15)).
- `ts_rank` is not BM25. It is called with normalization flag 1, which divides by
  1 + log(document length), so there is simple length normalization but no BM25-style
  term-frequency saturation and no corpus-wide IDF. Adequate for fusion with vector
  results; revisit if keyword quality falls short.

## Alternatives considered

- **Keep the in-memory BM25 index:** fine for tests, but rebuilt on every start, not
  shared between instances, and bounded by memory.
- **OpenSearch / Elasticsearch:** better ranking (BM25, analyzers), but a second system
  to run and keep in sync, with permissions duplicated.
- **STORED generated column** (the first version in PR #2): adding one to an existing
  table rewrites the whole table under an exclusive lock, which review flagged for
  startup on large tables. The trigger was adopted to avoid that and to keep `tsv`
  correct during rolling upgrades. Since in-place upgrades were later removed
  (ADR 0005), a generated column would work again for new tables; the trigger was kept
  because it is tested and equivalent.
- **Computing `tsv` in the upsert statement:** an older writer could update `content`
  and leave a stale `tsv`.
- **`pg_search` / ParadeDB BM25 extension:** better ranking, but an extension not
  available on most managed Postgres services.
