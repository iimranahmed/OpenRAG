# Research: Persist Sync State Across Restarts

## R1. Where the state lives
- **Decision**: a table `<chunk table>_sync_state` in the same database, one row per
  source: `source` (PK), `cursor`, `synced_at` (DB clock), `documents`, `chunks`,
  `skipped`.
- **Rationale**: the state describes the index, so it belongs with it (one backup, one
  URL, no new service). One row per source keeps the "last successful sync" simple; no
  history needed.
- **Alternatives**: a file next to the app (lost in containers, not shared between
  instances); a row in the chunk table (mixes kinds of data, breaks `count()` and the
  ACL indexes); a generic key-value table shared by all indexes (state of two indexes
  could mix).

## R2. State shares the index's lifetime (FR-004)
- **Decision**: when `_ensure_schema` creates the chunk table, it drops any leftover
  `<table>_sync_state` and creates it fresh, in the same transaction and under the
  existing `openrag:schema:<table>` advisory lock. When the chunk table exists but the
  state table doesn't (tables from before this feature, or dropped by hand), the state
  table is created empty.
- **Rationale**: ADR 0005's fix for a mismatch is "drop the table and sync again". If old
  positions survived, the next sync would be incremental against an empty index and
  index nothing. Missing state only ever means "sync fully", which is always safe.
- **Constitution IV**: creating a missing table is allowed; the reset only removes
  derived state at the moment its index is (re)created, never at a normal startup.
- **Alternatives**: a generation id stored in a column comment and matched by each row
  (more moving parts for the same effect); a foreign key (no parent row to point at).

## R3. Durable only if the whole index is durable
- **Decision**: `build_index` uses Postgres state only when every writer is the pgvector
  store (keyword store `postgres` or disabled). Any in-memory writer → in-memory state.
- **Rationale**: with pgvector + an in-memory keyword store, keeping positions across a
  restart would leave the in-memory keyword index empty forever (incremental syncs
  would skip unchanged files). Starting from scratch is correct whenever any part of the
  index was lost.

## R4. One sync per source at a time (FR-005)
- **Decision**: `pg_try_advisory_lock(hashtext('openrag:sync:<table>:<source>'))` on a
  connection held for the whole sync; released in `finally` (and by Postgres if the
  process dies). If not acquired → `SyncInProgress` → HTTP `423` (not
  `409`, which spec 004 uses for a source that needs fixing). In memory: a per-source
  `asyncio.Lock` checked with `locked()`.
- **Rationale**: session locks die with the connection, so a crashed instance can't leave
  a source locked forever. Refusing is simpler and more honest than queueing (spec
  assumption); the caller can retry.
- **Alternatives**: `SELECT … FOR UPDATE` on the state row (holds a transaction open for
  the whole sync; no row for never-synced sources); a "running" flag column (stale after
  a crash).

## R5. Never lose or move a position backwards (SC-003)
- **Decision**: load the position after taking the lock and save it (upsert) before
  releasing it; a failed sync saves nothing. With the lock, the last writer is always
  the latest sync.

## R6. Shown in `GET /v1/sources`
- **Decision**: add `last_sync: {at, documents, chunks, skipped} | null`; keep `cursor`.
  One query reads all rows. Rows for sources no longer configured are not shown (spec
  edge case; cleanup is #6).

## R7. Time
- **Decision**: `synced_at` defaults to `now()` in Postgres (one clock for all
  instances); in memory, `datetime.now(UTC)`. Returned as ISO 8601 with time zone.
