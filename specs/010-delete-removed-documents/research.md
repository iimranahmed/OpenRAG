# Research: Remove Chunks of Deleted Source Documents

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-30

No `NEEDS CLARIFICATION` items. Facts checked on `main` (d4d479d).

## R1. How deletion is detected (FR-001, FR-002)

**Decision**: the connector reports the document ids that currently exist via an
optional `document_ids() -> set[str] | None` method. Returning `None` (or not having
the method) means "cannot enumerate → no deletion inference" (FR-004). `FilesConnector`
returns ids from `_paths()` (same walk `fetch()` uses, so `include` and the git
`ls-files` filter apply); `GitConnector` inherits it. Stub connectors do not define it.

**Rationale**: the pipeline already trusts the connector for what exists; the id
convention `<source name>:<rel path>` (existing) makes the id list cheap and exact.
A walk or `git ls-files` is the same cost the sync already pays.

**Alternatives considered**: a tombstone feed from the source (no such API for local
files/git); comparing mtimes (cannot see deletion); tracking ids in a persisted state
table (that is #5/PR #36 and adds a store dependency).

## R2. Where deletion runs (FR-002, FR-005, FR-006)

**Decision**: `ingest()` in `worker/pipeline.py`, after `fetch()` completes
successfully:

1. `present = connector.document_ids()` (if the connector has it and it returns a
   set); else skip deletion.
2. `known = union over stores of store.document_ids(prefix=f"{connector.name}:")`
   (FR-007).
3. `stale = known - present`; for each id, `store.delete_document(id)` on every store;
   count `deleted += 1`.

Skipped files stay in `present` because `document_ids()` lists files, not what fetch
emitted (FR-006). A `SourceUnavailable` during `fetch()` aborts before step 1, so
nothing is deleted (FR-005).

**Rationale**: one place owns the pipeline; stores already have `delete_document`
per id. Deleting by id keeps the ACL and store API unchanged.

## R3. Store API (FR-007)

**Decision**: add `document_ids(prefix: str = "") -> set[str]` to the `ChunkStore`
protocol, implemented by:
- `InMemoryKeywordStore` / `InMemoryVectorStore`: scan `_chunks` for `c.document_id`.
- `PgVectorStore`: `SELECT DISTINCT document_id FROM {table} WHERE starts_with(document_id, %s)`
  (index on document_id is already monotonic-prefix friendly; no schema change).

**Rationale**: needed to know what to remove without re-reading the whole source into
memory; the prefix keeps it to the syncing source's ids (FR-003).

## R4. Sync result (FR-002, SC-004)

**Decision**: `SyncResult` gains `deleted: int = 0`; `ingest()` fills it. API
`/v1/sources/{name}/sync` and the CLI return the same dataclass, so no endpoint
change beyond the new field (additive).

## R5. Edge cases

- Empty folder after deletion: `present = set()`, all known ids removed.
- Rename: old id not in `present` → deleted; new id emitted by `fetch()` → indexed.
- Two sources: the prefix is `f"{connector.name}:"`, so `alpha` can't delete `beta:...`
  even when paths match (FR-003).
- Connector without `document_ids()` (stubs): `getattr(connector, "document_ids", None)`
  is None → skip; nothing deleted (FR-004).

## R6. Tests (FR-008)

- Memory (unit): delete a file then sync → stale chunks gone from both in-memory
  stores; rename; `deleted` count; two sources isolated; skipped file (include a PNG)
  not treated as deleted; stub connector (no `document_ids`) deletes nothing.
- pgvector (integration): same delete-and-sync case against real pgvector
  (`OPENRAG_TEST_PG_URL`), plus `document_ids(prefix)` returns only that source.
- API: sync result includes `deleted`; a missing folder (409) leaves chunks intact.
