# Feature Specification: Persist Sync State Across Restarts

**Feature Branch**: `006-persist-sync-state`

**Created**: 2026-12-30

**Status**: Draft

**Input**: User description: "Issue #5 — Persist sync state across restarts. Sync cursors (the per-source "synced up to here" position returned by each sync, e.g. "<mtime>|access=<fingerprint>") live only in the API process's memory (app.state.cursors), so every restart forgets them: the next sync of every source is a full re-sync, which re-reads every file and re-embeds every chunk (slow, and costs embedding API calls with a hosted model). GET /v1/sources also shows no cursor after a restart. Store sync state durably in the configured store (Postgres when vector_store is pgvector) so it survives restarts; with in-memory stores, state can stay in memory since the index itself is lost on restart. A sync with full=true must still ignore the stored cursor. A failed sync must not change the stored state. Multiple API instances may share one database. Also record when each source was last synced (time, documents/chunks/skipped counts) so GET /v1/sources can show it. This unblocks #24 (warn when a source's access settings haven't been applied by a sync yet). Short name: persist-sync-state."

**Tracking**: [#5](https://github.com/iimranahmed/OpenRAG/issues/5) · unblocks [#24](https://github.com/iimranahmed/OpenRAG/issues/24)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A restart doesn't trigger a full re-sync (Priority: P1)

An operator restarts OpenRAG (an upgrade, a configuration change, a crash). The next
sync of each source continues from where the last successful one stopped and only
processes what changed, instead of re-reading every file and re-computing every
embedding.

**Why this priority**: Today every restart makes the next sync of every source a full
one. With a hosted embedding model that costs money and time on every deploy; on large
sources it can take hours.

**Independent Test**: Sync a source, restart, sync again without changing anything: the
second sync processes 0 documents. Change one file, sync again: exactly 1 document.

**Acceptance Scenarios**:

1. **Given** a source synced successfully, **When** OpenRAG restarts and the source is
   synced again with nothing changed, **Then** 0 documents are processed.
2. **Given** the same, **When** one file changed before the second sync, **Then** only
   that file is processed.
3. **Given** a sync requested as a full re-sync, **When** it runs, **Then** it ignores
   the remembered position and processes everything, as today.
4. **Given** a sync that fails, **When** OpenRAG restarts, **Then** the remembered
   position is the one from the last successful sync.

---

### User Story 2 - The operator can see when each source was last synced (Priority: P2)

An operator lists the configured sources and sees, for each, when it was last synced
successfully and what that sync did (documents, chunks, files skipped), also after a
restart.

**Why this priority**: Without it, after a restart there is no way to tell whether a
source is up to date short of syncing it. It is also what #24 builds on.

**Independent Test**: Sync a source, restart, list sources: the source shows the time
and counts of that sync; a never-synced source shows that it hasn't been synced.

**Acceptance Scenarios**:

1. **Given** a source synced at time T with 12 documents, 77 chunks and 1 skipped file,
   **When** the operator lists sources after a restart, **Then** the source shows T and
   those counts.
2. **Given** a source never synced, **When** sources are listed, **Then** it shows that
   it has not been synced yet.

---

### User Story 3 - Several instances and rebuilt indexes stay correct (Priority: P2)

Two OpenRAG instances share one database, or an operator rebuilds the index by dropping
it and syncing again (the documented fix for a configuration mismatch). Remembered sync
positions never cause content to be skipped.

**Why this priority**: A remembered position that outlives the content it describes is
worse than none: after a rebuild, an incremental sync would index nothing and search
would come back empty.

**Independent Test**: Sync, drop and recreate the index, sync again: everything is
indexed. Start two syncs of the same source at once: both instances see a consistent
result.

**Acceptance Scenarios**:

1. **Given** a synced source, **When** its index is dropped and recreated, **Then** the
   next sync of that source is a full one and indexes everything.
2. **Given** two instances sharing a database, **When** both sync the same source at the
   same time, **Then** only one sync of that source runs at a time; the other gets a
   clear "sync already in progress" answer, and the remembered position is never lost
   or moved backwards.
3. **Given** an instance syncs a source, **When** another instance lists sources or syncs
   it next, **Then** it uses the position and status the first instance stored.

### Edge Cases

- **In-memory index**: the index itself is lost on restart, so the sync state is kept in
  memory too and a restart correctly starts from scratch.
- **Source removed from the configuration**: its remembered state is kept but not shown;
  removing indexed content and state for removed sources is #6.
- **Source renamed**: treated as a new source (full sync); the old name's state is
  orphaned like a removed source.
- **Access settings changed** (spec 001): the remembered position already carries an
  access fingerprint, so the next sync is full; nothing extra needed.
- **Embedding model or other index mismatch**: startup refuses until the index is
  rebuilt (ADR 0005); rebuilding resets the state (US3).
- **Clock differences between instances**: the stored "last synced" time is taken from
  one clock (the database), not each instance's.
- **A sync that skipped files** (spec 002): the remembered position includes the retry
  list, so unreadable files are still retried after a restart.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: After a successful sync, the source's sync position MUST be stored durably
  with the index (when the index is durable) and survive restarts.
- **FR-002**: A sync that fails MUST NOT change the stored position or status.
- **FR-003**: A full re-sync request MUST ignore the stored position; afterwards the
  new position is stored.
- **FR-004**: When an index is created anew (e.g. after being dropped), stored sync
  state for it MUST be discarded, so the next sync of each source is full.
- **FR-005**: Only one sync of a given source MUST run at a time across all instances
  sharing the index; a concurrent request MUST get a clear "already in progress" answer.
- **FR-006**: For each source, the last successful sync's time (from the database clock
  when durable), documents, chunks and skipped counts MUST be stored and shown when
  sources are listed, also after a restart; never-synced sources MUST say so.
- **FR-007**: With an in-memory index, sync state MUST be kept in memory only.
- **FR-008**: Automated tests MUST cover restart without re-sync, failure keeping the
  old state, full re-sync, index rebuild resetting state, concurrent syncs, and the
  listing, against the real database.

### Key Entities

- **Sync state**: per source and index: position (opaque, as returned by the connector),
  last successful sync time, counts (documents, chunks, skipped), updated by the sync
  that produced it.
- **Index**: the durable store of chunks; sync state belongs to it and shares its
  lifetime.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: After a restart, re-syncing an unchanged source processes 0 documents (it
  processed all of them before this feature).
- **SC-002**: 0 cases in testing where a rebuilt index stays empty after its next sync.
- **SC-003**: 0 lost or backwards-moving sync positions under concurrent syncs.
- **SC-004**: An operator can see each source's last sync time and counts in one
  request, before and after a restart.

## Assumptions

- Concurrent syncs of the same source are refused (not queued); different sources may
  sync in parallel.
- State of removed or renamed sources is not cleaned up here (#6 covers removal).
- No scheduler: syncs are still triggered by the API (scheduled syncs are separate work).
- The stored position is opaque: each connector decides its format, as today.
