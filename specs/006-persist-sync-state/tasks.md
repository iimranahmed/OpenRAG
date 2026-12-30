---
description: "Tasks for persisting sync state across restarts (issue #5)"
---

# Tasks: Persist Sync State Across Restarts

**Input**: Design documents from `/specs/006-persist-sync-state/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/sources-api.md, quickstart.md

**Tests**: MANDATORY (constitution, Principle III): every story's tests come before its
implementation and must fail first. Postgres behaviour is tested against real pgvector
(integration). US1 includes the Principle I check: an access change after a restart still
re-applies access rules to unchanged files.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [X] T001 Confirm the baseline gate on this branch (ruff, mypy, unit and integration tests green) before any change; no files change

---

## Phase 2: Foundational (blocks all stories)

- [X] T002 [P] Write protocol tests in tests/test_sync_state.py, parametrised over the in-memory and Postgres implementations (Postgres part marked integration): `get` of an unknown source is None; `save` then `get` returns cursor, documents, chunks, skipped and a time-zone-aware `synced_at` (fields per data-model.md `SyncState.cursor`, `SyncState.synced_at`, `SyncState.documents`, `SyncState.chunks`, `SyncState.skipped`); `save` replaces the previous row; `all()` returns every saved source; `lock(source)` held → a second `lock(source)` raises `SyncInProgress`, a different source does not; the lock is released after the block, also when it raises
- [X] T003 Add `SyncState` (dataclass), `SyncInProgress` (exception) and the `SyncStateStore` protocol (`get`, `all`, `save`, async-context-manager `lock`) to src/openrag/core/interfaces.py, per data-model.md `SyncState` (`SyncState.source` is the key; `SyncState.synced_at` is set by the store, not the caller)
- [X] T004 [P] Implement `InMemorySyncState` in src/openrag/indexing/sync_state.py (dict of `SyncState`; per-source `asyncio.Lock`, refused with `SyncInProgress` when already locked; `synced_at` = `datetime.now(UTC)`, research R7)
- [X] T005 Implement `PgSyncState` in src/openrag/indexing/pgvector.py, returned by `PgVectorStore.sync_state()`: table `<table>_sync_state` (columns per data-model.md `SyncState`; `synced_at timestamptz DEFAULT now()`, upsert sets it to `now()`); `lock` takes `pg_try_advisory_lock(hashtext('openrag:sync:<table>:<source>'))` on a pool connection held for the block and unlocks in `finally` (research R4)
- [X] T006 In `PgVectorStore._ensure_schema` (src/openrag/indexing/pgvector.py): when creating the chunk table, `DROP TABLE IF EXISTS` and create `<table>_sync_state` in the same transaction; when the chunk table exists but the state table doesn't, create it (still under the `openrag:schema:<table>` advisory lock); never alter an existing state table (research R2, Principle IV)
- [X] T007 Add `sync_state: SyncStateStore` to `Index` in src/openrag/indexing/factory.py: `PgSyncState` only when every writer is the pgvector store (keyword store `postgres` or disabled), otherwise `InMemorySyncState` (research R3); unit test for both choices in tests/test_sync_state.py

**Checkpoint**: T002 passes for both implementations.

---

## Phase 3: User Story 1 - A restart doesn't trigger a full re-sync (P1) 🎯 MVP

**Goal**: syncs continue from the last successful position after a restart.

**Independent Test**: sync, rebuild the app on the same index, sync again → 0 documents; change one file → 1.

### Tests (write first, must fail)

- [X] T008 [P] [US1] In tests/test_api.py (pgvector, integration): sync a files source, create a new app on the same database (restart), sync again → `documents == 0`; touch one file → `documents == 1`; `?full=true` → all documents
- [X] T009 [P] [US1] In tests/test_api.py: a sync that fails (connector raises mid-sync) leaves the stored cursor and `last_sync` unchanged, in memory and on pgvector (integration)
- [X] T010 [P] [US1] In tests/test_api.py (pgvector, integration, Principle I): sync a restricted source, restart, change its `access` setting without touching files, sync → the unchanged files get the new access rules (a user removed from access no longer finds them)
- [X] T011 [P] [US1] In tests/test_api.py: pgvector store + in-memory keyword store → after a restart the next sync is full (research R3)

### Implementation

- [X] T012 [US1] In src/openrag/api/app.py: replace `app.state.cursors` with `index.sync_state`; `sync_source` takes `lock(name)`, reads the stored cursor (ignored when `full`), runs `ingest`, and saves `SyncState` (data-model.md `SyncState.cursor`, `SyncState.documents`, `SyncState.chunks`, `SyncState.skipped`) only on success; `cursor` in `/v1/sources` comes from the store
- [X] T013 [US1] Update the module docstring of src/openrag/api/app.py (sync state is no longer in memory) and make T008–T011 pass

**Checkpoint**: MVP: restarts no longer cause full re-syncs.

---

## Phase 4: User Story 2 - When each source was last synced (P2)

**Goal**: `GET /v1/sources` shows `last_sync` (contracts/sources-api.md).

**Independent Test**: sync, restart, list → time and counts shown; never-synced → `null`.

### Tests (write first, must fail)

- [ ] T014 [P] [US2] In tests/test_api.py: after a sync, `/v1/sources` shows `last_sync.at` (ISO 8601 with time zone), `documents`, `chunks`, `skipped` matching the sync result; an unsynced source shows `last_sync: null`; on pgvector the same after a restart (integration); a source removed from the config isn't listed

### Implementation

- [ ] T015 [US2] Add `LastSync` and `SourceInfo.last_sync` in src/openrag/api/app.py, filled from one `sync_state.all()` call (data-model.md `SyncState.synced_at`, `SyncState.documents`, `SyncState.chunks`, `SyncState.skipped`)
- [ ] T016 [US2] Wire the skipped count: if `SyncResult.skipped` exists on the branch (#29 merged), save `len(result.skipped)`; otherwise save 0 and leave a note in the PR, in src/openrag/api/app.py

---

## Phase 5: User Story 3 - Several instances and rebuilt indexes (P2)

**Goal**: stored positions never cause content to be skipped.

**Independent Test**: drop and recreate the index → next sync full; two concurrent syncs → one 409.

### Tests (write first, must fail)

- [ ] T017 [P] [US3] In tests/test_pgvector.py (integration): a new chunk table gets an empty state table; a leftover state table is emptied when the chunk table is created anew; an existing chunk table without a state table gets one created, and existing rows are untouched on a normal restart
- [ ] T018 [P] [US3] In tests/test_api.py (integration): sync, drop the chunk table, restart, sync → all documents indexed and searchable
- [ ] T019 [P] [US3] In tests/test_api.py (integration): two apps on the same database sync the same source at the same time → exactly one succeeds, the other gets 409 with "already in progress"; the stored cursor equals the successful sync's; a different source syncs in parallel. Run 20 times in a row before merge (Principle III)
- [ ] T020 [P] [US3] In tests/test_api.py: instance A syncs; instance B (another app, same database) lists sources and continues from A's position (integration)

### Implementation

- [ ] T021 [US3] Map `SyncInProgress` to `409 Conflict` with the contract's message in src/openrag/api/app.py; make T017–T020 pass (fixing T005/T006 as needed)

---

## Phase 6: Polish & Cross-Cutting

- [ ] T022 [P] Write docs/adr/0011-persist-sync-state-with-the-index.md (R1–R4) and add it to docs/adr/README.md
- [ ] T023 [P] Update README.md: replace "sync progress is kept in memory (a restart re-syncs everything)" with the new behaviour, `last_sync` in the sources example, the 409, and that dropping the table also forgets sync positions
- [ ] T024 [P] Update docs/feature-breakdown.md: #5 done
- [ ] T025 Final gate: ruff, mypy, unit tests, integration tests 3 times in a row (T019 20 times); walk through quickstart.md steps 1–4 against `make up`

---

## Dependencies & Execution Order

- Setup (T001) → Foundational (T002–T007) → US1 (T008–T013) → US2 (T014–T016) and US3 (T017–T021), in either order → Polish (T022–T025).
- US2 and US3 depend only on Foundational + T012 (the sync path); they don't depend on each other.
- T005 and T006 both edit src/openrag/indexing/pgvector.py: sequential. T012, T015, T016, T021 all edit src/openrag/api/app.py: sequential.

## Parallel Examples

- Foundational: T002 (tests) and T004 (in-memory store) in parallel after T003.
- US1 tests: T008, T009, T010, T011 together (same file, independent test functions).
- US3 tests: T017 (tests/test_pgvector.py) alongside T018–T020 (tests/test_api.py).
- Polish: T022, T023, T024 together.

## Implementation Strategy

1. MVP = Phases 1–3: restarts stop triggering full re-syncs (the issue's core).
2. Add US2 (visibility, unblocks #24) and US3 (safety under rebuilds and several instances).
3. US3's rebuild reset (T006) is part of Foundational, so even the MVP never leaves a rebuilt index empty.
