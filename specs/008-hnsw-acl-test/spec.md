# Feature Specification: Test That Hidden Rows Don't Shrink Results Through the HNSW Index Path

**Feature Branch**: `008-hnsw-acl-test`

**Created**: 2026-12-30

**Status**: Draft

**Input**: User description: "Issue #27 — test that hidden rows don't shrink results through the HNSW index path. test_hidden_rows_do_not_shrink_visible_results (FR-008 of spec 001) uses 305 rows. At that size the planner picks a sequential scan, not HNSW, so the test passes with or without SET hnsw.iterative_scan = relaxed_order, and wouldn't catch a regression there. It still proves hidden content isn't returned and visible results aren't lost on the exact-scan path. Expected: a test that forces the HNSW index path (e.g. a session with enable_seqscan = off, or enough rows that the planner chooses the index, with EXPLAIN asserting an index scan) and shows an outsider still gets top_k visible rows when many closer rows are hidden, failing if iterative scan is disabled. Short name: hnsw-acl-test."

**Tracking**: [#27](https://github.com/iimranahmed/OpenRAG/issues/27) · reported by @abhinickz in the review of #23 (finding 3)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The HNSW path is covered by a test that actually depends on it (Priority: P1)

A maintainer changes the store's vector query or its HNSW settings. The test suite must
fail if the change lets hidden rows push visible rows out of a caller's top-k under the
HNSW index path — the case the current test cannot reach, because at 305 rows Postgres
chooses a sequential scan.

**Why this priority**: It is the only purpose of the feature. The existing FR-008 test
proves the exact-scan path; the approximate index path (where a post-filter drops hidden
neighbours and can leave an outsider with fewer than top_k results) is untested today.

**Independent Test**: run the new test against the current code — it passes; disable
iterative scan in the same scenario — it must fail (0 of 5 visible rows returned).

**Acceptance Scenarios**:

1. **Given** a table with many hidden rows closer to the query than a few visible rows,
   and a session forced to use the HNSW index (sequential scans disabled), **When** an
   outside caller searches with top_k = 5, **Then** all 5 visible rows come back and
   no hidden row appears.
2. **Given** the same setup with iterative scan disabled, **When** the same caller
   searches, **Then** the test fails — proving the assertion depends on the setting it
   claims to cover.
3. **Given** the same scenario, **When** the query runs, **Then** the plan is an index
   scan on the HNSW index (asserted in the test, not assumed from row count).

### Edge Cases

- **pgvector older than 0.8**: no iterative scan support; the "iterative on" half of
  the test cannot hold there. The test asserts the setting exists (or skips with a
  clear reason) rather than failing on an old server.
- **Planner picks a sequential scan despite `enable_seqscan = off`** (e.g. a very small
  table): the test asserts the plan is the HNSW index scan, so a setup that silently
  falls back to a scan fails loudly instead of passing vacuously.
- **Order of results**: with iterative scan in relaxed order the five visible rows may
  come back in any order; the assertion compares the set of ids.
- **Existing FR-008 test**: stays as is (it covers the exact-scan path); its docstring
  already points at #27 and is updated to reference the new test.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A test MUST force the HNSW index path (sequential scans disabled for the
  session) and MUST assert from the query plan that an index scan on the HNSW index is
  what ran.
- **FR-002**: In that forced setup, with hidden rows strictly closer to the query than
  the visible rows, an outside caller asking for top_k = 5 MUST receive all 5 visible
  rows and no hidden row.
- **FR-003**: The test MUST depend on iterative scan: with `hnsw.iterative_scan = off`
  in the same setup, the visible-row assertion MUST fail (it is the regression the test
  exists to catch).
- **FR-004**: The test MUST run against the real Postgres/pgvector service, like the
  other store integration tests, and skip with a clear reason when it is not configured.
- **FR-005**: The test MUST NOT change production code or behaviour: the store's search
  path, settings and results stay as they are.
- **FR-006**: A test run against a pgvector without iterative scan support (older than
  0.8) MUST not fail for the wrong reason — skip with a reason naming the version
  requirement.

### Key Entities

- **HNSW index scan**: the approximate vector search path the test forces.
- **Iterative scan setting**: `hnsw.iterative_scan` (relaxed_order on pgvector ≥ 0.8),
  the setting the test must be sensitive to.
- **Hidden / visible rows**: chunks the caller cannot see (closer to the query) and can
  see, the same shapes the existing ACL tests use.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: The new test passes with the current code, in the forced-HNSW setup,
  in at least 3 consecutive runs (no flakiness).
- **SC-002**: With iterative scan disabled, the same test fails, deterministically
  (5 of 5 runs).
- **SC-003**: The plan assertion confirms an HNSW index scan (no sequential scan).
- **SC-004**: The existing test suite's count and behaviour are otherwise unchanged.

## Assumptions

- Measurements on this codebase (pgvector 1.0.0, 200 hidden rows identical to the query,
  5 visible rows, `ef_search = 10`, `enable_seqscan = off`): iterative scan on → 5
  visible rows; off → 0. That setup is deterministic across runs (5/5 each).
- The test lives in `tests/test_pgvector.py` beside the existing hidden-rows test and
  uses the same chunk helper and fake embedder.
- Only the vector path is affected; keyword and hybrid search do not use HNSW.
