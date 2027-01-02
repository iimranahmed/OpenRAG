# Implementation Plan: Keyword Search Performance on Large Tables

**Branch**: `015-keyword-search-performance` | **Date**: 2026-12-31 | **Spec**: [spec.md](./spec.md) | **Issue**: [#15](https://github.com/iimranahmed/OpenRAG/issues/15)

## Summary

Make Postgres keyword search cost proportional to the rows that share the question's
*rarest* words instead of every row that shares a common word. `search_keyword` builds
a **tiered candidate set** in one SQL statement: rows with a rare question word (rare =
estimated frequency below 1%, read from the `tsv` column's planner statistics); if the
question has only common words, rows containing all of them (heading matches first),
capped at a pool of 2,000; and, when that gives the caller fewer than `top_k` visible
rows, a capped fill from rows with any question word. Candidates are ranked with
today's `ts_rank` over all question words; the permission and source clauses stay in
the same `WHERE` (ADR 0002). No schema change. Measured on a 1M-row table, mixed
questions drop from ~2.6 s to ~13 ms and all-common questions from 1.5–2.9 s to
0.12–0.25 s (research R1, R4; the narrow-user all-common case is at risk against
SC-001 and is settled by the 1M benchmark). A reproducible benchmark (`make bench-keyword`) measures
latency and relevance at up to 1M chunks, before and after.

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: existing (psycopg 3, psycopg_pool, pgvector); no new
runtime or dev dependencies

**Storage**: PostgreSQL 16 + pgvector; same chunk table, columns, `tsv` trigger and GIN
index; reads `pg_stats` for the `tsv` column (no new objects)

**Testing**: pytest; integration tests against real Postgres (`tests/test_pgvector.py`,
`OPENRAG_TEST_PG_URL`); a 2,000-chunk benchmark run as an integration test; manual 100k
and 1M benchmark runs

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package

**Performance Goals**: SC-001 p95 ≤ 200 ms keyword search at 1M chunks; SC-002 ≤ 2×
growth from 100k to 1M; SC-003 relevance ≥ 95% of before, no rare-word loss

**Constraints**: permission and source filters in the same statement (constitution I);
startup check-only, no schema change (IV); one round trip per search; same method
signature and retriever label (`pg_fts`); in-memory store unchanged (FR-007)

**Scale/Scope**: `src/openrag/indexing/pgvector.py` (`search_keyword` statement and two
constants), new `benchmarks/` package and a `Makefile` target, tests in
`tests/test_pgvector.py` and `tests/test_benchmark_keyword.py`, ADR 0004 update, README
note

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | The ACL clause is unchanged and stays in the candidate `WHERE` of every tier, so pools only ever contain visible rows; the fill tier guarantees `min(top_k, visible matches)` (contract K2/K3). Narrow-access and tiny-source tests run against real Postgres. | ✅ |
| II. Source-Aware, Pluggable Components | Postgres-store internal; `Searcher` protocol, `HybridRetriever`, in-memory store untouched; same semantics (FR-007). | ✅ |
| III. Test-First, Against Real Dependencies | Behaviour tests (K1–K8) written first against real Postgres; planner statistics only exist there. Tests that depend on statistics run `ANALYZE` explicitly; run 3× before merge. | ✅ |
| IV. Check-Only Startup | No schema change; existing tables benefit once analysed; nothing written at startup. | ✅ |
| V. Simplicity and Honesty | Two module constants, no new config knob; ADR 0004 records the trade-off (results differ from exhaustive ranking) and the measured figures, including any target not met. | ✅ |
| Workflow | Spec folder reuses the branch number/name; ADR 0004 amended (decision refined, not replaced); PR closes #15. | ✅ |

**Gate result: PASS.** **Post-design re-check: PASS** (no new storage, ACL clause
unchanged, benchmark isolated by its own URL variable).

## Project Structure

### Documentation (this feature)

```text
specs/015-keyword-search-performance/
├── spec.md, plan.md, research.md, data-model.md, quickstart.md
├── contracts/keyword-search.md, contracts/benchmark-cli.md
├── checklists/requirements.md
└── tasks.md            # /speckit-tasks
```

### Source Code

```text
src/openrag/indexing/pgvector.py     # search_keyword: tiered statement; _COMMON_LEXEME_FREQUENCY, _KEYWORD_POOL
benchmarks/__init__.py               # new, not packaged
benchmarks/keyword_search.py         # corpus generator, question set, timing, report, --baseline
Makefile                             # bench-keyword target
tests/test_pgvector.py               # K1–K8 behaviour tests (integration)
tests/test_benchmark_keyword.py      # 2,000-chunk benchmark smoke run (integration), cleanup check
docs/adr/0004-postgres-full-text-search-with-trigger.md   # Update (spec 015)
README.md                            # keyword search note: statistics, ANALYZE after bulk load
```

**Structure Decision**: the change is confined to the Postgres store's keyword
statement. The benchmark lives in a top-level `benchmarks/` package (excluded from the
wheel; linted and type-checked with the rest) so it can import `openrag` without being
shipped.

## Design

### Query shape (one statement, contract K1–K7)

1. `lx`: the question's lexemes (`to_tsvector(cfg, text)`), each with its estimated
   frequency from `pg_stats` for `(schema, table, 'tsv')` (missing → 0).
2. `rank_q`: OR of all lexemes (today's tsquery). `rare_q`: OR of lexemes with
   frequency < `_COMMON_LEXEME_FREQUENCY`. `all_q`: AND of all lexemes. `head_q`: AND of
   all lexemes restricted to weight A.
3. Candidates (each branch with the ACL and source clauses):
   - if `rare_q` is not null: rows `@@ rare_q` (not capped: rare by construction);
   - else: rows `@@ head_q` (capped) ∪ rows `@@ all_q` (capped at `_KEYWORD_POOL`);
   - fill: if fewer than `top_k` candidates, rows `@@ rank_q` not already present,
     capped at `_KEYWORD_POOL`.
4. Score candidates with `ts_rank(tsv, rank_q, 1)`; `ORDER BY score DESC, id LIMIT k`.

The fill branch is written so Postgres only executes it when needed (a `WHERE (SELECT
count(*) FROM first_tiers) < k` guard on a materialized CTE). Planner choices for the
capped all-common branch (bitmap vs sequential scan) are checked in the benchmark's
`EXPLAIN` output; if a plan regresses, the statement may set planner options locally
(`SET LOCAL` inside the search transaction), recorded in research R4.

### Benchmark

As in [contracts/benchmark-cli.md](./contracts/benchmark-cli.md) and research R5. It
uses `PgVectorStore` to create the table (real schema and trigger), `COPY` for bulk
load, `ANALYZE`, then times `search_keyword` (or, with `--baseline`, the old statement
kept in the benchmark module). It never reads the app config: it needs
`OPENRAG_BENCH_PG_URL`.

## Rollout

No breaking change and no rebuild. Existing tables get the speed-up once Postgres has
statistics for the `tsv` column (autovacuum's `ANALYZE`, or a manual `ANALYZE <table>`
after a large first sync — noted in the README). Until then every word counts as rare
and search behaves exactly as today. Search results can differ from today's for
questions that mix rare and common words (rows with the rare word now win, by design)
and for all-common questions on large tables (pool cap); both are covered by the
Clarification and measured by the benchmark.

## Complexity Tracking

No constitution violations to justify.
