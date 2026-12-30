# Implementation Plan: Remove Chunks of Deleted Source Documents

**Branch**: `010-delete-removed-documents` | **Date**: 2026-12-30 | **Spec**: [spec.md](./spec.md) | **Issue**: [#6](https://github.com/iimranahmed/OpenRAG/issues/6)

## Summary

Connectors that can list their source (files, git) expose the ids they currently
have (`document_ids()`). After a successful `fetch()`, `ingest()` compares that with the
ids each store holds for the source's prefix and deletes the ones no longer present,
reporting `deleted` in `SyncResult`. Connectors that cannot enumerate (stubs) trigger no
deletions; a failed sync deletes nothing. See [research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: existing (psycopg, pgvector); no new dependencies

**Storage**: PostgreSQL + pgvector and in-memory stores; no schema change (a
`SELECT DISTINCT document_id ... WHERE starts_with(...)` read and the existing
`delete_document`)

**Testing**: pytest; unit tests for memory stores and the pipeline; pgvector
integration tests against the real service

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package

**Performance Goals**: one extra id query per store per sync (same order as the sync
itself); no change to search

**Constraints**: deletions scoped to the syncing source's name prefix; fail-safe when
enumeration is unavailable; nothing deleted on a failed sync; skipped files not treated
as deleted; Principle I unchanged

**Scale/Scope**: `core/interfaces.py` (ChunkStore, optional connector method),
`worker/pipeline.py`, `indexing/memory.py`, `indexing/vector_memory.py`,
`indexing/pgvector.py`, `connectors/files.py`, `connectors/git.py` (inherits),
tests, README

## Constitution Check

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | Deletion only removes content; no new read path; scoped per source prefix. | ✅ |
| II. Source-Aware, Pluggable Components | Optional `document_ids()` on the connector; stores get a `document_ids(prefix)` method; no caller special-casing. | ✅ |
| III. Test-First, Against Real Dependencies | Tests first; pgvector path tested against the real service. | ✅ |
| IV. Check-Only Startup | No schema change; deletion happens during sync, not startup. | ✅ |
| V. Simplicity and Honesty | Explicit `deleted` count; fail-safe no-op when enumeration is unavailable. | ✅ |
| Workflow | Feature-level; no ADR. PR closes #6. | ✅ |

**Gate result: PASS.** **Post-design re-check: PASS.**

## Project Structure

```text
src/openrag/core/interfaces.py        # ChunkStore.document_ids(prefix)
src/openrag/connectors/files.py       # document_ids() from _paths()
src/openrag/indexing/memory.py        # document_ids(prefix)
src/openrag/indexing/vector_memory.py # document_ids(prefix)
src/openrag/indexing/pgvector.py      # document_ids(prefix)
src/openrag/worker/pipeline.py        # delete stale ids after fetch; SyncResult.deleted
tests/test_connectors.py, test_api.py, test_pgvector.py, test_vector_and_hybrid.py
README.md (sync section)
```

## Rollout

No migration. On the next sync of each files/git source, documents no longer present
are removed. Stub connectors are unaffected.
