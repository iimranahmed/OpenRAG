# Implementation Plan: Persist Sync State Across Restarts

**Branch**: `006-persist-sync-state` | **Date**: 2026-12-30 | **Spec**: [spec.md](./spec.md) | **Issue**: [#5](https://github.com/iimranahmed/OpenRAG/issues/5)

## Summary
Each successful sync's position and status are saved per source in a small table next to
the chunk table (`<table>_sync_state`). The table is created and reset together with the
chunk table, so dropping the index also forgets every position and the next sync is
full. A session-level Postgres advisory lock per source lets only one instance sync a
source at a time; others get `409`. With any in-memory store in the index, state stays in
memory (the index is lost on restart anyway). `GET /v1/sources` gains `last_sync`.
See [research.md](./research.md).

## Technical Context
**Language/Version**: Python ≥ 3.11 · **Dependencies**: existing (FastAPI, psycopg 3,
pgvector) · **Storage**: PostgreSQL; one new table per chunk table, created with it ·
**Testing**: pytest; API tests in memory, sync-state tests against real pgvector ·
**Target Platform**: Linux server / Docker · **Project Type**: web service + library ·
**Performance Goals**: one extra single-row read and write per sync; listing sources is
one query · **Constraints**: startup creates only missing tables (Principle IV); a
failed sync never writes; positions never lost under concurrent syncs · **Scale/Scope**:
`core/interfaces.py`, new `indexing/sync_state.py`, `indexing/pgvector.py`,
`indexing/factory.py`, `api/app.py`, `worker/pipeline.py` (skipped count, once #29 is
in), README, ADR 0011.

## Constitution Check
| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware | Sync state holds no content or ACLs; access fingerprint stays in the opaque cursor, so access changes still force a full sync (spec 001). | ✅ |
| II. Pluggable | New `SyncStateStore` protocol; in-memory and Postgres implementations behave the same (tests run against both). | ✅ |
| III. Test-First, real deps | Test tasks first; restart, failure, rebuild and concurrency tests run against real pgvector; the concurrency test is run repeatedly before merge. | ✅ |
| IV. Check-Only Startup | Startup only *creates a missing* state table (full schema, under the existing schema advisory lock); it never alters existing tables or data. A new chunk table resets the state table in the same transaction (both are derived data; this is the "rebuild by re-sync" path, not a migration). | ✅ |
| V. Simplicity/Honesty | One table, one lock; refused (not queued) concurrent syncs with a clear 409; listing says "never synced" instead of guessing. | ✅ |
| Workflow | New persistent schema → ADR 0011 in this PR. | ✅ |

**Gate: PASS.** Post-design re-check: PASS (no new violations; see research R1–R7).

## Project Structure

### Documentation (this feature)
```text
specs/006-persist-sync-state/
├── plan.md  research.md  data-model.md  quickstart.md
├── contracts/sources-api.md
└── tasks.md            # /speckit-tasks
```

### Source Code (repository root)
```text
src/openrag/
├── core/interfaces.py        # SyncStateStore protocol, SyncState, SyncInProgress
├── indexing/sync_state.py    # InMemorySyncState
├── indexing/pgvector.py      # PgSyncState: <table>_sync_state, advisory lock per source
├── indexing/factory.py       # Index.sync_state: durable only if every writer is durable
├── worker/pipeline.py        # SyncResult.skipped count (after #29)
└── api/app.py                # load/save around ingest; 409; last_sync in /v1/sources
tests/
├── test_sync_state.py        # protocol tests, both implementations (pg part = integration)
├── test_api.py               # restart, failure, full, 409, listing
└── test_pgvector.py          # state table created/reset with the chunk table
docs/adr/0011-persist-sync-state-with-the-index.md
```

**Structure Decision**: single project, existing layout; one new module.

## Dependencies
- **#29** (skip binary files) adds `SyncResult.skipped`. Whichever of #29 and this lands
  second wires `skipped` into the saved status; until then it is stored as 0.
- **#24** builds on `last_sync` (out of scope here).

## Complexity Tracking
None.
