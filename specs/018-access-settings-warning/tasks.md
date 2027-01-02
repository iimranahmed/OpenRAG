---
description: "Tasks for warning when a source's settings haven't been applied by a sync yet (issue #24)"
---

# Tasks: Warn When a Source's Settings Haven't Been Applied by a Sync Yet

**Input**: Design documents from `/specs/018-access-settings-warning/`

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/sources-api.md, quickstart.md

**Tests**: MANDATORY (constitution, Principle III): every story's tests come before its
implementation and must fail first. Restart scenarios run against real pgvector
(integration) as well as the in-memory index. The feature changes no filtering; the
Principle I check is that a restricted source with a pending access change is reported,
and that the report leaks no access values or fingerprints.

## Format: `[ID] [P?] [Story] Description`

## Phase 1: Setup

- [X] T001 Confirm the baseline gate on this branch (ruff, format, mypy, unit and integration tests green) before any change; no files change

---

## Phase 2: Foundational (blocks all stories)

- [X] T002 [P] Write unit tests in tests/test_pipeline_settings.py for `settings_applied(source, state)` per data-model.md "Applied status" (inputs `SyncState.settings`): `None` state → False; state with `settings=None` → False; state saved with `source_settings(source)` → True; same state after the source's `access` changed → False; after `options` (e.g. `include`) changed → False; after only `auth.secret_ref` or `sync` changed → True (holds with and without PR #51)
- [X] T003 Write unit tests in tests/test_pipeline_settings.py for `unapplied_sources(sources, states)`: returns, in configuration order, each configured source that isn't applied paired with its stored `SyncState` (or None); applied sources and stored states of sources no longer configured are left out
- [X] T004 Implement `settings_applied(source: SourceConfig, state: SyncState | None) -> bool` and `unapplied_sources(sources, states: Mapping[str, SyncState]) -> list[tuple[SourceConfig, SyncState | None]]` in src/openrag/worker/pipeline.py, next to `source_settings` (research R1, R2)
- [X] T005 In `sync_source` in src/openrag/api/app.py, replace the inline `previous.settings == settings` comparison with `settings_applied(source, previous)` when choosing `since` (research R1); existing tests in tests/test_api.py must stay green unchanged, in particular `test_access_change_after_restart_applies_to_unchanged_files` (Principle I: a changed access still forces a full re-sync)

**Checkpoint**: T002-T003 pass; the existing suite is green.

---

## Phase 3: User Story 1 - The operator sees which sources need a sync when OpenRAG starts (P1) 🎯 MVP

**Goal**: one startup warning per not-applied source, naming the fix; none for the others.

**Independent Test**: sync a source, change its access, restart: a warning names it and the fix; sync, restart: no warning.

### Tests for User Story 1 (write first, must fail)

- [X] T006 [P] [US1] Write unit tests in tests/test_pipeline_settings.py for `unapplied_warning(source, state) -> str` against contracts/sources-api.md "Startup log": "changed since its last sync at <synced_at ISO>" wording for a state with other settings; "no sync is recorded" wording for None; "(including access)" and "the old access" only when `source.access` is set; both end with `Sync it: POST /v1/sources/<name>/sync`; the text never contains the stored or current fingerprint, nor any configured user or group name (FR-005)
- [X] T007 [US1] Write startup-log tests in tests/test_api.py, parametrised over `memory` and `pgvector` (pgvector marked `needs_pg`), using `caplog` on logger `openrag.api.app` at WARNING and the existing `files_source` / `pg_app` helpers: (a) pgvector: sync `ledger` public, start a new app with `access` restricted to group `payments` → exactly one warning naming `ledger` with the "changed since" wording (US1.1); sync it, start again → no warning for `ledger` (US1.2); (b) both backends: a never-synced source → one "no sync is recorded" warning (US1.3); (c) pgvector: every source synced with current settings → no such warnings (US1.4); (d) pgvector: only `include` changed → a "changed since" warning (implemented: the contract adds "(including access)" for every source with configured access, and every `files` source has it, so the test doesn't assert its absence; the no-access wording is covered in T006 with a Jira source); (e) pgvector, the issue's upgrade case: sync a source, drop only the `<table>_sync_state` table (chunks stay), start again → a "no sync is recorded" warning for it and `settings_applied: false` once US2 is in (US1.3)
- [X] T008 [US1] Write a test in tests/test_api.py (pgvector) that startup with a not-applied source changes nothing: the sync-state row (`SyncState.settings`, `SyncState.synced_at`, cursor) and search results for a member and a non-member are the same before and after the restart (FR-006, FR-007)

### Implementation for User Story 1

- [X] T009 [US1] Implement `unapplied_warning(source, state)` in src/openrag/worker/pipeline.py with the exact wording of contracts/sources-api.md "Startup log" (research R4)
- [X] T010 [US1] In `lifespan` in src/openrag/api/app.py, after all writers are opened and before `yield`: read `index.sync_state.all()` once, and for each entry of `unapplied_sources(config.sources, states)` log `unapplied_warning(...)` at WARNING on a module logger `log = logging.getLogger(__name__)`; no lock, no writes, errors propagate (research R3)

**Checkpoint**: T006-T008 pass; US1 works alone (quickstart steps 1-3, log part).

---

## Phase 4: User Story 2 - The operator can check at any time whether each source's settings are in force (P1)

**Goal**: `GET /v1/sources` shows `settings_applied` per source, live.

**Independent Test**: change access and restart → `settings_applied: false`; sync → `true` without a restart.

### Tests for User Story 2 (write first, must fail)

- [X] T011 [US2] Extend tests in tests/test_api.py (memory and pgvector) for `SourceInfo.settings_applied` per data-model.md `SourceInfo.settings_applied` and contracts/sources-api.md: never-synced → `false` with `last_sync: null` (US2.4); after a successful sync → `true` in the next listing with no restart (US2.2); pgvector: access changed and restarted → `false` with `last_sync` still shown (US2.1); a sync that fails (source folder removed → 409) → still `false` (US2.3); the response never contains the fingerprint (FR-005)
- [X] T012 [US2] Write a two-instance test in tests/test_api.py (pgvector): two apps on the same table with the same changed configuration; instance A syncs the source; instance B's next listing shows `settings_applied: true` (US2.5, SC-003)

### Implementation for User Story 2

- [X] T013 [US2] Add `settings_applied: bool` to `SourceInfo` in src/openrag/api/app.py and set it in `list_sources` with `settings_applied(s, stored.get(s.name))`, from the states already read for `last_sync` (research R5; data-model.md `SourceInfo.settings_applied`)

**Checkpoint**: T011-T012 pass; both stories work independently.

---

## Phase 5: Polish & Cross-Cutting Concerns

- [X] T014 [P] Update README.md: in "Upgrading from a version without `access`" and the `GET /v1/sources` row of the API table, say that startup warns about sources whose settings aren't applied yet and that `settings_applied` shows it, and that syncing the source clears it
- [X] T015 [P] Update the module docstring of src/openrag/api/app.py to mention the startup check (spec 018)
- [X] T016 Run the full gate (`check.sh lint`, `test`, `int`) and walk through quickstart.md; record any deviation in this file. Done 2027-01-02: lint clean, 269 unit tests passed, integration 358 passed three runs in a row, no test tables left in public. Quickstart steps 1-4 are covered by the API tests against real pgvector (restart = a new app on the same table) rather than run by hand with `make up`. Deviation: T007 (d), see there

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 → US1 and US2 (independent of each other; both need T004) → Phase 5.
- Within each story: tests first (must fail), then implementation.
- T005 and T010/T013 all edit src/openrag/api/app.py: do them one after another.
- T002, T003, T006 share tests/test_pipeline_settings.py: [P] only against tasks in other files.

## Parallel Examples

- Phase 2: T002 and T003 share a new file: write them together; T002 is [P] only against T005's preparation.
- US1: T006 (tests/test_pipeline_settings.py) in parallel with T007 (tests/test_api.py).
- Polish: T014 and T015.

## Implementation Strategy

- **MVP**: Phases 1-3 (startup warning): the operator can no longer miss a pending access change.
- **Then**: Phase 4 (listing field) for monitoring and the issue's test.
- **Merge order**: if PR #52 (spec 017) lands first, add its admin headers to the listing calls in T011-T012; if PR #51 (spec 016) lands first, add a T002 case: a changed `auth.email` → False (research R7).
