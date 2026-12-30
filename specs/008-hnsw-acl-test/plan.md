# Implementation Plan: Test Hidden Rows Don't Shrink Results Through the HNSW Index Path

**Branch**: `008-hnsw-acl-test` | **Date**: 2026-12-30 | **Spec**: [spec.md](./spec.md) | **Issue**: [#27](https://github.com/iimranahmed/OpenRAG/issues/27)

## Summary

Add one integration test in `tests/test_pgvector.py` that forces the HNSW index path
(session `enable_seqscan = off` via the DSN), asserts the plan uses the HNSW index,
and checks an outside caller still gets all 5 visible rows when 200 closer rows are
hidden — a result that must fail if `hnsw.iterative_scan` is disabled. The existing
FR-008 test stays and keeps covering the exact-scan path. No production code changes.
See [research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: existing (psycopg, pgvector); no new dependencies

**Storage**: PostgreSQL + pgvector; read-only test; temporary table per test as the
existing integration tests do

**Testing**: pytest; one new integration test against real pgvector, skipping cleanly
when `OPENRAG_TEST_PG_URL` is unset or pgvector < 0.8

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package

**Performance Goals**: test-only; a few hundred rows and one query, well under a second

**Constraints**: no production code change; no flakiness (deterministic setup);
must fail if iterative scan is disabled

**Scale/Scope**: `tests/test_pgvector.py` only, plus spec documents and a one-line
docstring update in the existing FR-008 test

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | The test asserts hidden rows never appear and visible results are not lost — the ACL guarantee on the approximate path. | ✅ |
| II. Source-Aware, Pluggable Components | Postgres-store test only; no protocol change. | ✅ |
| III. Test-First, Against Real Dependencies | This is a test-first addition against the real pgvector service; shown to pass 3× and to fail with iterative scan off. | ✅ |
| IV. Check-Only Startup | No schema or data change. | ✅ |
| V. Simplicity and Honesty | One test, no production change; the plan assertion keeps it honest when the planner would otherwise fall back. | ✅ |
| Workflow | Test-only change closing a review finding; no ADR (no project-wide decision). PR closes #27. | ✅ |

**Gate result: PASS.** **Post-design re-check: PASS.**

## Project Structure

### Documentation (this feature)

```text
specs/008-hnsw-acl-test/
├── spec.md, plan.md, research.md, quickstart.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code

```text
tests/test_pgvector.py   # new test_hidden_rows_do_not_shrink_results_through_hnsw_index_path
                         # (plus the existing test's docstring pointer to it)
```

## Rollout

Test-only; no runtime impact. Runs wherever the existing pgvector integration suite
runs (`make test-integration`, CI).
