# Feature Specification: Drop the Unused ACL GIN Indexes

**Feature Branch**: `007-drop-unused-acl-indexes`

**Created**: 2026-12-30

**Status**: Draft

**Input**: User description: "Issue #26 — permission GIN indexes on acl_users / acl_groups are never used. PgVectorStore creates USING gin (acl_users) and USING gin (acl_groups). Behind the permission predicate `acl_public OR %(user)s = ANY(acl_users) OR acl_groups && %(groups)s::text[]` Postgres doesn't use them (EXPLAIN ANALYZE on 20k rows shows a sequential scan). They cost write time, take identifier budget, and the startup check warns when they're missing. Decide, measuring first: drop the two indexes and their startup check, or restructure the predicate so they can be used. Update ADR 0002 if the approach changes. Short name: drop-unused-acl-indexes."

**Tracking**: [#26](https://github.com/iimranahmed/OpenRAG/issues/26) · reported by @abhinickz in the review of #23 (finding 2)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Indexes that are never used are not created or maintained (Priority: P1)

An operator runs OpenRAG on a large chunk table. Every write has to maintain two GIN
indexes on the ACL columns that no query plan ever uses; the table also reserves
identifier space and a startup warning for them. After this change those two indexes
are not created, and their maintenance cost is gone, with no change to what any caller
can find.

**Why this priority**: It is a pure cost with no benefit. It is the whole feature.

**Independent Test**: Create a new chunk table, inspect `pg_indexes`: the two ACL GIN
indexes are absent, the HNSW, document_id and tsv indexes are present. Search results
for every user are identical to before.

**Acceptance Scenarios**:

1. **Given** a newly created chunk table, **When** the operator inspects its indexes,
   **Then** there are no GIN indexes on `acl_users` or `acl_groups`; the document_id,
   embedding (HNSW) and `tsv` indexes are still created.
2. **Given** any caller, **When** they run vector, keyword or hybrid search,
   **Then** the results are exactly the same as before this change — the permission
   filter still runs in the query (ADR 0002) and hidden rows are still hidden.
3. **Given** an existing table that still carries the two old indexes, **When**
   OpenRAG starts, **Then** it starts normally and writes nothing: the old indexes are
   left in place (startup is check-only, ADR 0005).

### User Story 2 - The startup check no longer asks for indexes that are not created (Priority: P2)

An operator reads the startup log. After this change it no longer warns about a
missing `acl_users`/`acl_groups` index, because those indexes are no longer part of the
expected schema.

**Why this priority**: The warning would otherwise keep telling operators to rebuild
something the code deliberately stopped creating.

**Independent Test**: Drop one of the retained indexes (e.g. the HNSW one) and start:
the warning still fires for that index and for no other.

**Acceptance Scenarios**:

1. **Given** a table from before this change whose ACL GIN indexes were dropped by the
   operator, **When** OpenRAG starts, **Then** there is no missing-index warning for
   them.
2. **Given** a table missing a retained index (e.g. the HNSW or `tsv` index), **When**
   OpenRAG starts, **Then** the existing warning still names it.

### Edge Cases

- **Existing tables with the old indexes**: they are left untouched at startup (ADR
  0005); operators who want to reclaim the space can drop them by hand, or rebuild the
  table.
- **Keyword-only tables** (`keyword_search=False`, no `tsv` check): the retained index
  list is the same minus `tsv`, unchanged by this feature.
- **Table name length**: removing two derived index names frees identifier budget, but
  the existing 40-byte table-name limit and the names still created do not change; no
  behaviour change for a legal name.
- **The permission predicate itself does not change**: this feature does not attempt to
  make the ACL indexes usable (see research R1 for the measurement that decided this).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: New chunk tables MUST NOT create GIN indexes on `acl_users` or
  `acl_groups`.
- **FR-002**: The startup check MUST NOT list the two dropped indexes among the indexes
  it expects, and MUST NOT warn when they are absent.
- **FR-003**: The indexes that are still created (document_id, HNSW embedding, `tsv`
  when keyword search is on) MUST keep their names, creation and startup checks
  unchanged.
- **FR-004**: The permission filter in the store query MUST NOT change: vector, keyword
  and hybrid search return exactly the same results for every caller as before, and
  hidden content stays hidden (constitution Principle I).
- **FR-005**: Startup MUST stay check-only (ADR 0005): an existing table that still has
  the two old indexes is not altered, and nothing is dropped or written.
- **FR-006**: ADR 0002 (the permission-in-the-store-query decision) MUST record that the
  two ACL indexes are not created and why, so a future reader does not add them back.
- **FR-007**: Automated tests MUST cover: a new table has no ACL GIN indexes and still
  has the retained ones; a table missing a retained index still warns; an existing
  table that has the old indexes is left unchanged at startup; ACL visibility (hidden
  content stays hidden, visible results are not lost) still holds against the real
  database.

### Key Entities

- **Chunk table indexes**: the derived indexes created with the chunk table
  (document_id, embedding HNSW, `tsv`).
- **Permission predicate**: the `WHERE` clause applied to every search
  (ADR 0002), unchanged by this feature.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 0 GIN indexes on `acl_users` or `acl_groups` on a newly created table.
- **SC-002**: Search results (ids and scores) for a given query and caller are identical
  before and after the change, across vector, keyword and hybrid search.
- **SC-003**: 0 startup warnings about a missing `acl_users`/`acl_groups` index on a
  table that lacks them; a missing retained index still produces its warning.
- **SC-004**: Writing N rows to a fresh table creates 2 fewer indexes to maintain than
  before (document_id, HNSW, `tsv` only).

## Assumptions

- Measurements on this codebase (20k rows, pgvector 1.0.0) show Postgres never uses
  either ACL GIN index behind the permission predicate; the `tsv` GIN index is used for
  selective keyword queries. Dropping them is therefore the chosen option; restructuring
  the predicate is out of scope (research R1).
- Existing tables keep their old indexes until rebuilt or dropped by hand; no migration
  is added (ADR 0005 forbids startup data changes).
- ADR 0002 is amended with a note rather than superseded, because the enforcement
  decision itself does not change.
