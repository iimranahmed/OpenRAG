# Contract: Keyword search benchmark command

**Feature**: [spec.md](../spec.md) · **Plan**: [plan.md](../plan.md)

A maintainer tool, not part of the installed package or the default test run.

```text
make bench-keyword CHUNKS=1000000 [JSON=out.json] [ARGS=--baseline]   # wraps the command below
OPENRAG_BENCH_PG_URL=postgresql://postgres:test@localhost:55432/postgres \
  .venv/bin/python -m benchmarks.keyword_search \
      [--chunks N] [--seed S] [--repeat R] [--json PATH] [--keep] [--baseline]
```

| Option | Default | Meaning |
|---|---|---|
| `--chunks` | 100000 | Corpus size (up to at least 1,000,000) |
| `--seed` | 15 | Random seed; same seed and size → same corpus and questions |
| `--repeat` | 20 | Timed runs per question after one warm-up run |
| `--json` | none | Also write the report as JSON, for before/after comparison |
| `--keep` | off | Keep the corpus table for manual `EXPLAIN` (prints its name) |
| `--baseline` | off | Time the exhaustive (pre-015) query shape instead of `search_keyword`, for "before" figures on the same corpus |

Behaviour:
- Refuses to start without `OPENRAG_BENCH_PG_URL` (it never falls back to the
  application's `vector_store.url`), so it cannot touch a real index.
- Creates `bench_kw_<random>` with the real `PgVectorStore` schema and bulk-loads it
  (`COPY`), then `ANALYZE`s it so planner statistics exist, then runs the question set
  through `PgVectorStore.search_keyword` (the code under test, not a copy of its SQL).
- Computes the reference ("exhaustive") result for each question with today's query
  shape, so relevance (SC-003) is measured against the old behaviour on the same data.
- Prints a table per question kind: median ms, p95 ms, results, relevance vs
  exhaustive, planted-rare recall, hidden returned; then the `EXPLAIN (ANALYZE,
  BUFFERS)` of one `common` question.
- Exit code 0 when it completes; non-zero on errors. It reports, it does not gate:
  targets are checked by a person against SC-001..SC-004.
- Drops its table on exit, including on Ctrl-C, unless `--keep`.
