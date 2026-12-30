---
description: "Task list for 010-delete-removed-documents (issue #6)"
---

# Tasks: Remove Chunks of Deleted Source Documents

**Input**: `specs/010-delete-removed-documents/` ([plan](./plan.md), [spec](./spec.md), [research](./research.md), [data-model](./data-model.md), [quickstart](./quickstart.md))

**Tests**: MANDATORY (constitution, Principle III); written first and failing before
each implementation task. The pgvector path is tested against the real service.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1 (deleted document disappears), US2 (per-source isolation, fail-safe)

---

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` and `make test-integration` on `010-delete-removed-documents` and record a green baseline

---

## Phase 2: User Story 1 - A deleted document disappears after the next sync (Priority: P1) 🎯

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T002 [P] [US1] Memory tests in `tests/test_vector_and_hybrid.py` (or a new `tests/test_deletions.py`): index folder A+B; delete A and ingest again → A's chunks gone from both in-memory stores, B still found; rename → old id gone, new id indexed; `result.deleted == 1`; no deletions → `deleted == 0` (FR-001, FR-002)
- [X] T003 [P] [US1] pgvector integration in `tests/test_pgvector.py`: after delete + reingest, `search`/`search_keyword` return no chunk of the deleted document; `document_ids(prefix)` returns only that source's ids (FR-007)

### Implementation for User Story 1

- [X] T004 [US1] `core/interfaces.py`: `ChunkStore.document_ids(prefix: str = "")`; `connectors/files.py`: `document_ids()` from `_paths()` (git inherits); `indexing/memory.py`, `vector_memory.py`, `pgvector.py`: implement `document_ids(prefix)` (research R1, R3)
- [X] T005 [US1] `worker/pipeline.py`: after `fetch()` completes, compute `stale = store ids with prefix - present`, delete from every store, set `SyncResult.deleted` (research R2, R4). T002/T003 pass

---

## Phase 3: User Story 2 - Per-source isolation and fail-safe behaviour (Priority: P1)

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [X] T006 [P] [US2] Tests: two sources `alpha`/`beta` with the same relative path — syncing `alpha` after deleting its file leaves `beta`'s chunks (FR-003); a connector without `document_ids` (a stub, or a fake) deletes nothing (FR-004); a missing folder (`SourceUnavailable`) deletes nothing (FR-005); a binary/skipped file still listed is NOT deleted (FR-006)

### Implementation for User Story 2

- [X] T007 [US2] `worker/pipeline.py`: treat a missing `document_ids` (or `None`) as "cannot enumerate → skip deletion"; the prefix filter uses `f"{connector.name}:"`; deletion runs only after a successful fetch. T006 passes

---

## Phase 4: Polish

- [X] T008 [P] README: note deletion on sync and the `deleted` count; quickstart is in the spec folder
- [X] T009 Final gate: `ruff check src tests`, `ruff format --check src tests`, `mypy src`, `make test`, `make test-integration` three times; commit, open PR with `Closes #6`

---

## Dependencies

T001 → T002/T003 → T004 → T005 → T006 → T007 → T008 → T009.
