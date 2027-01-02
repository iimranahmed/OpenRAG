# 0011. Store sync state with the index it describes

- **Status:** Accepted
- **Date:** 2026-12-30
- **Related:** [#5](https://github.com/iimranahmed/OpenRAG/issues/5), [#24](https://github.com/iimranahmed/OpenRAG/issues/24), `specs/006-persist-sync-state/`, [0005](0005-check-only-startup-rebuild-by-resync.md)

## Context

Each sync returns a position (cursor) that the next sync continues from. It lived in the
API process's memory, so every restart made the next sync of every source a full one:
every file re-read and every chunk re-embedded, which is slow and costs money with a
hosted embedding model. Several instances may share one database, and ADR 0005's fix for
a mismatched index is "drop the table and sync again".

## Decision

We will store, per source, the last successful sync's position, time and counts in a
table `<chunk table>_sync_state` next to the chunk table.

- The state table is created together with the chunk table, and any leftover one is
  reset then: rebuilding the index forgets every position, so the next sync is full.
  An existing chunk table without a state table gets one created (missing state only
  ever means "sync fully"). Existing tables are never altered (ADR 0005).
- State is durable only when every part of the index is (pgvector with Postgres keyword
  search, or keyword search off). Any in-memory store keeps state in memory too.
- One sync per source at a time, across instances, through a session-level advisory lock
  keyed on (table, source), held for the sync on its own connection outside the pool;
  a second request gets `423`. The lock dies with its connection, so a crashed instance
  can't leave a source locked. That connection is idle until the save, so it turns off
  `idle_session_timeout` (Postgres 14+) and uses TCP keepalives: otherwise a server or
  proxy dropping idle sessions would lose the lock and the sync's progress (#53).
- The state is saved over the lock's connection, after checking the chunk table is the
  one the sync started with. A sync that lost its lock, or whose index was rebuilt
  meanwhile, saves nothing and reports `503` (review of #36).
- Each saved state records a fingerprint of the source's type, options and access plus
  `INDEXING_VERSION`. When it differs, the stored cursor is ignored and the sync is full:
  a restart used to hide a changed `path` or `include`, and an upgrade that indexes
  differently (e.g. PDFs, #41) must re-read everything once. Raise `INDEXING_VERSION`
  in `worker/pipeline.py` for such changes.
- State is written only after a successful sync; a failure keeps the previous one.
- `GET /v1/sources` shows `last_sync`, read from the same table.

## Consequences

- Restarts no longer cause full re-syncs; deploys stop costing a full re-embed.
- Dropping only the state table is a safe way to force full syncs.
- State of sources removed from the config stays until cleanup lands (#6).
- A sync holds one extra database connection (the lock) for its duration, outside the
  pool, so many syncs at once can't starve searches. Postgres' `max_connections` is the
  limit instead: when it refuses the lock's connection, the sync doesn't start and
  returns `503` naming `max_connections` (#53).
- Concurrent syncs of one source are refused, not queued: callers retry.

## Alternatives considered

- **A file next to the app:** lost in containers, not shared between instances.
- **A row in the chunk table:** mixes kinds of data; affects counts and the ACL indexes.
- **A generation id matched per row instead of resetting the table:** same effect, more
  moving parts.
- **`SELECT … FOR UPDATE` or a "running" flag instead of an advisory lock:** a long open
  transaction, no row for never-synced sources, or a flag left stale after a crash.
