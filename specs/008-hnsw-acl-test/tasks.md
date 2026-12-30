---
description: "Task list for 008-hnsw-acl-test (issue #27)"
---

# Tasks: Test Hidden Rows Don't Shrink Results Through the HNSW Index Path

**Input**: `specs/008-hnsw-acl-test/` ([plan](./plan.md), [spec](./spec.md), [research](./research.md), [data-model](./data-model.md), [quickstart](./quickstart.md))

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, quickstart.md

**Tests**: This feature *is* a test (constitution, Principle III: written first, against
the real pgvector service). "Red" here means: the test passes on correct code and fails
deterministically when `hnsw.iterative_scan` is disabled.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1 (the HNSW path is covered by a test that depends on it)

---

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` and `make test-integration` on `008-hnsw-acl-test` and record a green baseline

---

## Phase 2: User Story 1 - The HNSW path is covered by a test that actually depends on it (Priority: P1) 🎯

**Goal**: an integration test that forces the HNSW index path, asserts the plan uses
the index, and shows an outsider gets all 5 visible rows with 200 closer hidden rows —
and fails if iterative scan is off (FR-001..FR-004).

**Independent Test**: run the new test — passes; set `hnsw.iterative_scan = off` in
the same setup — fails with 0 visible rows (5/5 runs).

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T002 [US1] In tests/test_pgvector.py add `test_hidden_rows_do_not_shrink_results_through_hnsw_index_path`:
  build a session DSN with `options=-c enable_seqscan=off` (research R1), open a store
  with `ef_search=10` on a temporary table, upsert 200 hidden chunks whose content is
  `"ledger reconciliation"` (ACL `groups={"payments"}`) and 5 visible chunks
  `"banana doc {i}"` (`public=True`) (research R2, data-model.md); assert the `EXPLAIN`
  of the store's vector query contains `Index Scan using ..._embedding_hnsw_idx` and
  not `Seq Scan` (research R3); run `store.search("ledger reconciliation", Principal("bob"), 5)`
  and assert the result set is exactly `v0..v4` and no hidden id (FR-001, FR-002);
  skip with a reason when `OPENRAG_TEST_PG_URL` is unset or pgvector < 0.8 (FR-006)

### Implementation for User Story 1

- [X] T003 [US1] No production code change (FR-005). Verify FR-003: with
  `hnsw.iterative_scan = off` in the same setup the visible-row assertion fails
  deterministically (documented in quickstart.md; check 5 runs)
- [X] T004 [US1] Update the existing `test_hidden_rows_do_not_shrink_visible_results`
  docstring to point at the new test as the HNSW-path coverage; keep the exact-scan test
  unchanged otherwise

---

## Phase 3: Polish

- [X] T005 [P] Confirm no other docs need a change (the existing docstring already
  referenced #27; quickstart covers the manual check)
- [X] T006 Final gate: `ruff check src tests`, `ruff format --check src tests`,
  `mypy src`, `make test`, `make test-integration` three times (SC-001); commit, open
  the PR with `Closes #27`

---

## Dependencies

T001 → T002 → T003 → T004 → T005 → T006.
