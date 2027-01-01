---
description: "Task list for 015-keyword-search-performance (issue #15)"
---

# Tasks: Keyword Search Performance on Large Tables

**Input**: `specs/015-keyword-search-performance/` ([plan](./plan.md), [spec](./spec.md), [research](./research.md), [data-model](./data-model.md), [contracts](./contracts/), [quickstart](./quickstart.md))

**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/, quickstart.md

**Tests**: MANDATORY (constitution, Principle III). Behaviour tests are written first
and must fail (or, for guarantees that already hold, be shown to pass on the old code
and keep passing) before the implementation task they cover. Planner statistics and
`ts_rank` only exist in Postgres, so they are integration tests against real pgvector
(`OPENRAG_TEST_PG_URL`); tests that depend on statistics run `ANALYZE` on their table.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1 (fast at scale), US2 (same relevant content for every user),
  US3 (repeatable benchmark)

---

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` and `make test-integration` (3 runs) on `015-keyword-search-performance` and record a green baseline and the leftover-table count (0)
- [X] T002 Create the `benchmarks/` package (`benchmarks/__init__.py`); confirm it stays out of the wheel (pyproject.toml `[tool.hatch...] packages = ["src/openrag"]`) and add it to the ruff and mypy paths in the Makefile `lint`/`typecheck` targets

---

## Phase 2: Foundational (blocking: US1 and US2 are measured with it)

**Purpose**: the corpus generator and timing harness that produce the before/after
evidence (research R5, contract [benchmark-cli.md](./contracts/benchmark-cli.md)).

- [X] T003 [P] Unit tests in tests/test_benchmark_keyword.py for the pure parts of the generator: same seed and size give identical rows and questions; the word distribution is skewed (most common word in > 50% of rows, planted rare terms in ≤ 50 rows each); sources include `tiny` at ≤ 1%; a `narrow` group sees ≈ 1% of rows; every question kind in data-model.md BenchmarkQuestion.kind (including `no_access`) is present
- [X] T004 Implement the corpus and question generator in benchmarks/keyword_search.py (seeded Zipf-like vocabulary of everyday + technical words, planted rare terms, sources, ACL mix, question set with `relevant_ids` per data-model.md BenchmarkQuestion) so T003 passes
- [X] T005 Implement loading in benchmarks/keyword_search.py: refuse to run without `OPENRAG_BENCH_PG_URL`; create `bench_kw_<random>` through `PgVectorStore` (hash embedder) so schema and trigger are the real ones; bulk-load with `COPY`; `ANALYZE`; drop the table in a `finally` (and on SIGINT) unless `--keep`
- [X] T006 Implement timing and reporting in benchmarks/keyword_search.py: warm-up + `--repeat` timed runs of `PgVectorStore.search_keyword` per question; `--baseline` runs the pre-015 statement (copied into the module as `BASELINE_SQL`); per-kind median/p95, result count, hidden-returned count, relevance per research R5 (planted recall; all-words precision vs baseline; visible-count check via an exhaustive count query); `EXPLAIN (ANALYZE, BUFFERS)` of one `common` question; `--json PATH`; CLI per contract benchmark-cli.md
- [X] T007 Record the "before" figures: run `--baseline` at 100k and 1M chunks against a throwaway database and save the JSON reports outside the repo (for the ADR and PR, T024)

**Checkpoint**: before-figures exist; the harness can time any `search_keyword` change.

---

## Phase 3: User Story 1 - Keyword search stays fast as the index grows (Priority: P1) 🎯 MVP

**Goal**: work per search is bounded by the rarest useful words (rare tier) or a capped
all-words pool (all-common questions) (FR-001, contract K7; research R1–R4).

**Independent Test**: benchmark at 1M chunks: p95 ≤ 200 ms (SC-001); 100k → 1M growth
≤ 2× (SC-002); common-word-only questions still return results.

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T008 [P] [US1] Integration test in tests/test_pgvector.py: on an analysed table where one word is in every row and another in a few rows, a question with both words returns exactly the rows with the rare word first-tier (contract K4, K6a), ranked by both words (K5)
- [X] T009 [P] [US1] Integration test in tests/test_pgvector.py: a question made only of words present in every row still returns `top_k` results, all containing every question word (spec US1 scenario 3; contract K6b), and a heading (weight A) match is among them when one exists (FR-002)
- [X] T010 [P] [US1] Integration test in tests/test_pgvector.py: on a table that has never been analysed (no `pg_stats` rows for `tsv`), results equal today's OR-query results for the same question (research R2 edge case)

### Implementation for User Story 1

- [X] T011 [US1] In src/openrag/indexing/pgvector.py add `_COMMON_LEXEME_FREQUENCY = 0.01` and `_KEYWORD_POOL = 2000` with comments citing research R3/R4, and rewrite the `search_keyword` statement: lexemes with frequencies from `pg_stats` (schema-qualified to the store's table, `tsv` column; missing → 0), `rank_q`/`rare_q`/`all_q`/`head_q`, rare tier or capped heading + all-words tier, `ts_rank(tsv, rank_q, 1)` ordering; ACL and source clauses unchanged in every branch (plan Design steps 1–4; contract K1, K4–K7)
- [X] T012 [US1] Run the benchmark at 100k and 1M (after-figures); if SC-001/SC-002 are missed, tune `_KEYWORD_POOL` (1,000 vs 2,000), `_COMMON_LEXEME_FREQUENCY` (0.5%/1%/2%) and, only if a plan regresses, one `SET LOCAL` planner option for the all-words branch (research R4 risk); record the chosen values and figures in research.md R3/R4

**Checkpoint**: US1 tests pass; mixed and all-common questions are bounded.

---

## Phase 4: User Story 2 - Faster search finds the same relevant content, for every user (Priority: P1)

**Goal**: no relevance loss beyond SC-003, rare words never crowded out, and narrow
access or small source filters still get `min(top_k, visible matches)` (FR-002..FR-005,
FR-007; contract K2, K3, K8).

**Independent Test**: benchmark relevance ≥ 95% of before, planted-rare recall 100%;
narrow-user and tiny-source questions return `min(50, visible)` with 0 hidden (SC-003,
SC-004); the integration tests below.

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [X] T013 [P] [US2] Integration test in tests/test_pgvector.py: a user who can see ~1% of rows that contain a common word, asking a question with a rare word that only hidden rows contain plus the common word, gets `min(top_k, visible matches)` results, none hidden (FR-004; contract K2, K3 — the fill tier)
- [X] T014 [P] [US2] Integration test in tests/test_pgvector.py: with `sources=["tiny"]` where `tiny` holds a small share of the matches, the result has `min(top_k, tiny's matches)` rows, all from `tiny` (FR-005; K2, K3)
- [X] T015 [P] [US2] Integration test in tests/test_pgvector.py: ranking still prefers rows matching more question words and heading matches, and ties come back in `id` order (FR-002; K5); questions with no searchable words return `[]` (K1); `keyword_search=False` still raises (K8)
- [X] T016 [P] [US2] Confirm the existing ACL and keyword tests in tests/test_pgvector.py (`test_keyword_search_ranks_stems_and_enforces_acl`, `test_keyword_search_handles_odd_queries`, the hidden-rows-do-not-shrink-results tests in vector/keyword/hybrid modes), the in-memory keyword tests and the startup/schema-check tests pass unchanged, and the diff adds no table, column, index or trigger (FR-007, FR-008)

### Implementation for User Story 2

- [X] T017 [US2] In src/openrag/indexing/pgvector.py add the fill tier to the `search_keyword` statement: when the earlier tiers give fewer than `top_k` visible rows, add rows matching any question word not already present, capped at `_KEYWORD_POOL`, guarded so it only runs when needed (plan Design step 3; contract K3)
- [X] T018 [US2] Run the benchmark at 1M and check SC-003 (relevance per kind vs `--baseline`, planted recall) and SC-004 (narrow-user, no-access and tiny-source counts, 0 hidden), and the `no_access` p95 against SC-001 (spec Edge Cases; research R1 "Known limit"); fix and re-run until met or, per research R1/R4, record any miss for the PR and ADR and raise it for a spec decision — done: values and misses recorded in research.md R7

**Checkpoint**: US1 + US2 tests pass three runs in a row; benchmark shows SC-001..SC-004.

---

## Phase 5: User Story 3 - Maintainers can measure keyword search at scale, repeatably (Priority: P2)

**Goal**: one documented command runs the benchmark, cleans up, and stays out of the
default test run (FR-009, FR-010; SC-005).

**Independent Test**: `make bench-keyword CHUNKS=10000` on a clean database completes,
prints the report and leaves 0 tables; the default `make test` does not run it.

### Tests for User Story 3 (MANDATORY - write first) ⚠️

- [X] T019 [P] [US3] Integration test in tests/test_benchmark_keyword.py: run the benchmark entry point at 2,000 chunks against `OPENRAG_TEST_PG_URL`; it exits 0, the report has every question kind with latency, relevance and hidden-returned = 0, and afterwards no `bench_kw_%` table exists (SC-005)
- [X] T020 [P] [US3] Test in tests/test_benchmark_keyword.py: without `OPENRAG_BENCH_PG_URL` the command exits non-zero with a message naming the variable and does not connect anywhere; `--keep` leaves the table and prints its name (test drops it)

### Implementation for User Story 3

- [X] T021 [US3] Add the `bench-keyword` target to the Makefile (`CHUNKS`, `JSON`, `ARGS` variables; requires `OPENRAG_BENCH_PG_URL`) per contracts/benchmark-cli.md, and make the 2,000-chunk run in T019 use the same entry point
- [X] T022 [US3] Check `make test` (no database) skips T019 and never starts the 1M run; check CI time is not materially increased by T019

**Checkpoint**: all three stories independently verified.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [X] T023 [P] Update docs/adr/0004-postgres-full-text-search-with-trigger.md with an "Update (spec 015)" section: tiered candidates, statistics source, cutoff and pool values, before/after table (T007, T012, T018), the trade-off allowed by the Clarification, any SC miss; replace the "can get slow" consequence (FR-012, SC-006); update docs/adr/README.md if its summary line changes
- [X] T024 [P] Update README.md keyword-search notes: speed-up relies on `ANALYZE` statistics (autovacuum; run `ANALYZE <table>` after a large first sync) and how to run `make bench-keyword`; mark #15 done in docs/feature-breakdown.md
- [X] T025 Run quickstart.md end to end: `make lint typecheck test`, `make test-integration` three times in a row, leftover tables = 0, benchmark at 100k and 1M; put the before/after table in the PR description (SC-006)
- [X] T026 Mark completed tasks `[X]` in this file

---

## Dependencies & Execution Order

- **Setup (T001–T002)** → **Foundational (T003–T007)** → US1 (T008–T012) → US2
  (T013–T018) → US3 (T019–T022) → Polish (T023–T026).
- T011 and T017 edit the same statement in src/openrag/indexing/pgvector.py, so US2's
  implementation follows US1's; US2's tests (T013–T016) can be written alongside US1's.
- US3's tests and Makefile target (T019–T022) depend only on Foundational and can run
  in parallel with US1/US2 implementation.
- T012 and T018 need T006 (timing) and T007 (before-figures).

## Parallel Opportunities

- T003 with T002 once the package exists.
- T008, T009, T010 (US1 tests) and T013–T016 (US2 tests): same file but independent
  test functions; write them together before T011.
- T019–T021 (US3) in parallel with T011/T017.
- T023 and T024 (docs) in parallel.

## Implementation Strategy

1. **MVP (US1)**: Setup + Foundational + US1 — the issue's latency problem fixed and
   measured.
2. **US2** completes the permission and relevance guarantees (the fill tier) and must
   land in the same PR: US1 alone could return fewer than `top_k` visible rows to a
   narrow user, which constitution Principle I forbids.
3. **US3** makes the benchmark a maintained tool; then Polish (ADR, README, PR figures).
