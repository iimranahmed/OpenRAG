---
description: "Task list for 007-drop-unused-acl-indexes (issue #26)"
---

# Tasks: Drop the Unused ACL GIN Indexes

**Input**: `specs/007-drop-unused-acl-indexes/` ([plan](./plan.md), [spec](./spec.md), [research](./research.md), [data-model](./data-model.md), [quickstart](./quickstart.md))

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, quickstart.md

**Tests**: MANDATORY (constitution, Principle III). Written first and failing before
each implementation task. Index names only exist in Postgres, so the tests are
integration tests against real pgvector.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1 (indexes not created), US2 (startup check stops expecting them)

---

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` and `make test-integration` on `007-drop-unused-acl-indexes` and record a green baseline

---

## Phase 2: User Story 1 - Indexes that are never used are not created or maintained (Priority: P1) 🎯

**Goal**: a new chunk table has no `acl_users` / `acl_groups` GIN indexes; search results
for every caller are identical (FR-001, FR-004, FR-005).

**Independent Test**: create a new table, inspect `pg_indexes`: the two ACL GIN indexes
are absent and the retained ones are present; ACL visibility tests still pass.

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T002 [P] [US1] Integration test in tests/test_pgvector.py: a freshly created table's index list (from `pg_indexes`, excluding the primary key) is exactly `{t}_document_id_idx`, `{t}_embedding_hnsw_idx`, `{t}_tsv_idx` — no `{t}_acl_users_idx`, no `{t}_acl_groups_idx` (FR-001). Must fail on the current code, which creates all five
- [X] T003 [P] [US1] Integration test in tests/test_pgvector.py: a table created before this change (simulated by adding the two ACL GIN indexes back with `CREATE INDEX`) still opens cleanly, keeps its indexes and writes nothing (FR-005, ADR 0005). The existing ACL visibility tests (`test_restricted_source_is_hidden_from_outsiders`, `test_members_get_the_same_results_as_when_public`, `test_hidden_rows_do_not_shrink_visible_results`) are the FR-004 evidence and must keep passing unchanged

### Implementation for User Story 1

- [X] T004 [US1] In src/openrag/indexing/pgvector.py remove the two `CREATE INDEX ... USING gin (acl_users|acl_groups)` statements from `_CREATE_TABLE` and the `{users_idx}` / `{groups_idx}` format args in `_ensure_schema` (research R2, `data-model.md` Chunk table indexes). T002 passes; run `make lint typecheck test`

---

## Phase 3: User Story 2 - The startup check no longer expects the dropped indexes (Priority: P2)

**Goal**: no missing-index warning for `acl_users`/`acl_groups`; retained indexes keep
their warning (FR-002, FR-003).

**Independent Test**: a table missing only the ACL indexes starts with no warning; a
missing retained index (e.g. HNSW) still warns.

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [X] T005 [P] [US2] Integration test in tests/test_pgvector.py: drop `{t}_embedding_hnsw_idx` and re-run `_ensure_schema` → caplog warns about the HNSW index and mentions neither `acl_users_idx` nor `acl_groups_idx`; a table that never had the ACL indexes (the default now) logs no warning at all on reopen (FR-002, FR-003)

### Implementation for User Story 2

- [X] T006 [US2] In src/openrag/indexing/pgvector.py remove `{t}_acl_users_idx` and `{t}_acl_groups_idx` from the `expected` list in `_check_existing_table` (research R2, `data-model.md` Startup index check). T005 passes

---

## Phase 4: Polish

- [X] T007 [P] docs/adr/0002-enforce-permissions-in-the-store-query.md: add a note that the two ACL GIN indexes are not created because the permission predicate is never index-driven in the current query shape (measured, #26); do not re-add them without measuring (FR-006, research R5). README rebuild note: mention the dropped indexes and how to drop them on an existing table (quickstart)
- [X] T008 Final gate: `ruff check src tests`, `ruff format --check src tests`, `mypy src`, `make test`, `make test-integration` three times; commit the work, open the PR with `Closes #26`, request review

---

## Dependencies

T001 → T002/T003 → T004 → T005 → T006 → T007 → T008.
