# Research: Fetch a Document and Its Chunks

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-30

Facts checked on `main` (d4d479d). No `NEEDS CLARIFICATION` items.

## R1. Store method (FR-003)

**Decision**: `ChunkStore.document_chunks(document_id, principal) -> list[Chunk]`.
- In-memory stores: chunks with `c.document_id == document_id` and `c.acl.allows(principal)`,
  sorted by `(position, id)`.
- `PgVectorStore`: `SELECT <_COLUMNS> FROM {table} WHERE document_id = %s AND <_ACL_CLAUSE>
  ORDER BY position, id` (the existing `document_id` index); no embedding returned.

**Rationale**: the ACL filter stays in the store query (ADR 0002), the same clause as
search; ordering is the chunker's `position`.

## R2. Route shape (FR-001, edge cases)

**Decision**: `@app.get("/v1/documents/{document_id:path}")` so ids containing `/`
(`docs:guide/setup.md`) match; FastAPI decodes `%3A`/`%2F` in the path.

**Rationale**: the id convention is `<source>:<relative path>`, which contains `:`
and often `/`. A non-path parameter would 404 on nested paths.

## R3. No existence leak (FR-002)

**Decision**: read the caller-visible chunks; if the list is empty → **404** (same
body as an unknown id). Never say "forbidden" or "hidden".

**Rationale**: Principle I — the API must not let a caller probe whether a hidden
document exists. 404 for both "not found" and "not visible".

## R4. Response shape (FR-001)

```json
{"id": "docs:notes.md", "chunks": [{"id": "...", "document_id": "docs:notes.md",
  "position": 0, "content": "...", "metadata": {"path": "notes.md", "breadcrumb": "..."},
  "acl": {"public": true, "users": [], "groups": []}}]}
```

## R5. Tests (FR-006)

- `tests/test_api.py`: public document → 200 and ordered chunks; restricted → 404 for
  outsider and anonymous, 200 for a member; unknown id → 404; id with `/` and `:`
  resolves; `/openapi.json` contains the new path and `/v1/search` is unchanged.
- `tests/test_vector_and_hybrid.py`: `document_chunks` ACL filter + order on the
  in-memory stores.
- `tests/test_pgvector.py` (integration): the same against real pgvector.
