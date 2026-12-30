# Quickstart: Test Hidden Rows Don't Shrink Results Through the HNSW Index Path

## Run the test

```bash
docker run -d --rm --name openrag-pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg16
OPENRAG_TEST_PG_URL=postgresql://postgres:test@localhost:55432/postgres \
  pytest -q tests/test_pgvector.py -k hnsw_index_path
```

Expect: 1 passed. It skips with a clear reason when `OPENRAG_TEST_PG_URL` is unset or
pgvector is older than 0.8.

## Verify it depends on iterative scan (FR-003)

With the test setup (200 hidden rows identical to the query, 5 visible rows,
`enable_seqscan = off`, `ef_search = 10`):

- `hnsw.iterative_scan = relaxed_order` (the store sets this) → 5 visible rows
- `hnsw.iterative_scan = off` → 0 visible rows

The test asserts the plan is an HNSW index scan; if the planner ever falls back to a
sequential scan the test fails rather than passing for the wrong reason.

## What this covers that the existing test doesn't

`test_hidden_rows_do_not_shrink_visible_results` (spec 001 FR-008) uses 305 rows;
there the planner picks a sequential scan, so it passes with or without iterative
scan. The new test forces the approximate index path, where post-filtering can drop
hidden neighbours and shrink an outsider's result list.
