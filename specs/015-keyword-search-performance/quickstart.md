# Quickstart: validating keyword search performance (spec 015)

**Feature**: [spec.md](./spec.md) · **Contracts**: [keyword-search.md](./contracts/keyword-search.md), [benchmark-cli.md](./contracts/benchmark-cli.md)

## Prerequisites

- The dev environment (`make install`) and Docker.
- A throwaway Postgres with pgvector (never your real index):

```bash
docker run -d --rm --name openrag-pg-test -e POSTGRES_PASSWORD=test \
  -p 55432:5432 pgvector/pgvector:pg16
export OPENRAG_TEST_PG_URL=postgresql://postgres:test@localhost:55432/postgres
export OPENRAG_BENCH_PG_URL=$OPENRAG_TEST_PG_URL
```

## 1. Correctness and permissions (every change)

```bash
make test-integration
```

Expected: all tests pass, including the new keyword-search tests (common-word-only
question returns results; rare word found among common ones; narrow-access user gets
`min(top_k, visible)` results with no hidden ones; tiny-source filter; ranking prefers
more words and heading matches; no-term question returns `[]`). Run it three times in a
row (constitution Principle III) and check no tables are left behind:

```bash
docker exec openrag-pg-test psql -U postgres -tAc \
  "select count(*) from pg_tables where schemaname='public'"   # → 0
```

## 2. Before/after benchmark (SC-001..SC-004)

Before (exhaustive query shape) and after (`search_keyword`), same seed and corpus:

```bash
make bench-keyword CHUNKS=100000  JSON=before-100k.json ARGS=--baseline
make bench-keyword CHUNKS=1000000 JSON=before-1m.json  ARGS=--baseline
make bench-keyword CHUNKS=100000  JSON=after-100k.json
make bench-keyword CHUNKS=1000000 JSON=after-1m.json
```

`--baseline` times today's exhaustive query shape (the reference query the benchmark
already computes), because the benchmark itself lands with this feature.

Check against the spec:

| Criterion | Where to read it | Target |
|---|---|---|
| SC-001 | `after-1m` overall p95 | ≤ 200 ms |
| SC-002 | `after-1m` p95 ÷ `after-100k` p95 | ≤ 2.0 |
| SC-003 | `after-1m` relevance vs exhaustive; planted-rare recall | ≥ 95%; 100% |
| SC-004 | `narrow_user`, `no_access` and `tiny_source` rows: results; hidden returned | min(50, visible); 0 |
| Edge case | `no_access` p95 | ≤ 200 ms |
| SC-005 | table count after the run | 0 |

## 3. Record the figures

Copy the before/after tables into ADR 0004's update and the pull request (SC-006).
