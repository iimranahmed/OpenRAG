# Research: Detect an Embedding Model Change

**Feature**: [spec.md](./spec.md) · **Date**: 2026-12-29 · facts from `main` (80c3638)

## R1. Embedder identity (FR-004)
- **Decision**: the `Embedder` protocol gains `identity: str`. `HashEmbedder.identity =
  "hash"`; `OpenAICompatibleEmbedder(provider="openai", ...)` → `"<provider>/<model>"`
  (e.g. `openai/text-embedding-3-small`, later `openai/nomic-embed-text` via Ollama).
  `build_embedder` passes the configured provider. Server address, key and batch size are
  not part of it.
- **Rationale**: the store only needs a stable string; keeping it on the embedder keeps the
  store unaware of config classes.

## R2. Where the record lives (FR-001)
- **Decision**: a comment on the `embedding` column, `openrag:embedder=<identity>`, written
  in the same transaction that creates the table (next to the existing `tsv` config
  comment). The startup catalog query already reads `col_description` for `embedding`.
- **Alternatives**: a metadata table (extra object to manage); a table comment (the `tsv`
  precedent uses column comments).

## R3. Check at startup (FR-002, FR-003, FR-005)
- **Decision**: in `_check_existing_table`, read the `embedding` comment:
  - marker present and different → `SchemaMismatchError`: `Table T was built with
    embedding model 'A', but the configured embedder is 'B'. <rebuild hint>`; if the size
    also differs, one message names both.
  - marker present and equal → OK.
  - no marker → `log.warning("Table T was created before OpenRAG recorded the embedding
    model, so a model change can't be detected. Rebuild it (drop and sync again) to enable
    the check.")` and continue; nothing is written (clarified option B).
- **Rationale**: the same pattern as the text-search config marker; check-only startup.

## R4. Docs
- README rebuild note mentions model changes; ADR 0005's "only the size is checked" cost
  note gets a link saying #22 now detects model changes for indexes built from now on
  (adding links/notes is allowed; the decision itself is unchanged). No new ADR.
