# 0005. Check-only startup; rebuild a mismatched table by re-syncing

- **Status:** Accepted
- **Date:** 2026-12-28
- **Related:** [PR #2](https://github.com/iimranahmed/OpenRAG/pull/2) (commit 652bf60), constitution Principle IV, [ADR 0004](0004-postgres-full-text-search-with-trigger.md)

## Context

Adding full-text search (ADR 0004) changed the chunk table's schema. The first versions
of PR #2 upgraded existing tables in place at startup: add the column, backfill in the
background in batches, build the GIN index `CONCURRENTLY`, coordinate instances with
advisory locks, retry until done. Five review rounds each found new edge cases (table
rewrites under lock, lock queues, orphaned invalid indexes, rolling-upgrade staleness,
maintenance giving up). All of it served only tables from the previous pre-release
version, and none were deployed.

The index is derived data: every chunk can be rebuilt from its source, and syncing is
idempotent.

## Decision

We will not migrate existing data in place. On startup, `PgVectorStore.open()`:

- **creates** a missing table with its full schema (indexes, trigger, config marker),
  under a transaction advisory lock so concurrent instances are safe;
- on an existing table, only **reads the catalog**: no DDL, no table locks;
- if the table doesn't match the configuration (embedding size; full-text column,
  trigger or text search config when keyword search is on), **fails with
  `SchemaMismatchError`** whose message names the fix: drop the table (or set another
  `vector_store.table`) and sync again;
- logs, but does not rebuild, missing or invalid indexes.

## Consequences

- Startup is fast and predictable and never blocks reads or writes on a big table.
- The code is much smaller and easier to review (PR #2 lost its maintenance machinery).
- Changing embedding model, embedding size or stemming language means a full re-sync,
  which costs time (and embedding API calls) on large corpora.
- Only the embedding **size** was checked at first, not the model, so a same-size model
  change mixed incompatible vectors silently. Since
  [#22](https://github.com/iimranahmed/OpenRAG/issues/22) (spec 005), new tables record
  the embedder (`provider/model`) and a change is refused at startup like any other
  mismatch; tables created earlier start with a warning until they are rebuilt. The
  record is a column comment, so overwriting it disables the check (with its own warning).
- Any future schema change must either be backwards compatible with existing tables or
  ship with this drop-and-re-sync path. A real in-place migration needs a spec that
  makes the case for it, and a new ADR superseding this one.

## Alternatives considered

- **In-place online migration at startup** (the earlier PR #2 design): works, but the
  complexity and edge cases far outweighed its value for a pre-release project.
- **A migration tool (Alembic and similar):** suited to source-of-truth data; for a
  derived index, rebuilding is simpler and always correct.
- **Silently recreating a mismatched table:** convenient, but would wipe an index
  without warning when the configuration is wrong by mistake.
