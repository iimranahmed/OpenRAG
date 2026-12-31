# Research: Test Hidden Rows Don't Shrink Results Through the HNSW Index Path

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-30

No `NEEDS CLEARIFICATION` items. Measurements on `main` (d4d479d) against a real
`pgvector/pgvector:pg16` container (pgvector 1.0.0), `HashEmbedder(dimensions=64)`.

## R1. How to force the HNSW path (FR-001)

**Decision**: set `enable_seqscan = off` AND `hnsw.iterative_scan = off` for the test's
session through the DSN, so the store's own `search()` runs on a connection where only
its own `SET hnsw.iterative_scan = relaxed_order` can turn iterative scan on (review of
#38: pgvector 1.0 defaults it on, so without this the test would pass even if the store
stopped setting it):
`postgresql://...?options=-c%20enable_seqscan%3Doff%20-c%20hnsw.iterative_scan%3Doff`.

**Why not a session `SET` inside the test**: the store's pool hands out connections
from a pool, and a `SET LOCAL` outside a transaction does not stick; a DSN option
applies to every pooled connection and leaves production code untouched (FR-005).

**Verified**: with the DSN option, the store's own `search()` query plan is
`Limit -> Index Scan using <table>_embedding_hnsw_idx ... Filter: (acl_public OR ...)`
— an HNSW index scan with the ACL predicate as a post-filter, not a sequential scan.
A direct `EXPLAIN` on the same query shape shows the same.

**Alternatives considered**:
- Enough rows that the planner chooses the index on its own: fragile — depends on
  statistics and table size, and needs a huge table for a test.
- Wrap the store's SQL with `SET LOCAL` on the same connection: the store owns its
  pool; the test would have to reimplement the query. The DSN option is the minimal
  hook.

## R2. A deterministic hidden/visible setup (FR-002, FR-003)

**Decision**: 200 hidden chunks whose text is *identical* to the query
(`"ledger reconciliation"`, so distance 0, and they are always the nearest
neighbours) restricted to group `payments`, plus 5 visible chunks with unrelated text
(`"banana doc {i}"`) that are public. `ef_search = 10`, `top_k = 5`, caller `bob`
(outside `payments`).

**Measured**:
- `hnsw.iterative_scan = relaxed_order` (what the store sets on pgvector ≥ 0.8):
  **5 visible rows returned**, 5/5 runs.
- `hnsw.iterative_scan = off`: **0 visible rows returned**, 5/5 runs.

That is the load-bearing difference the existing FR-008 test cannot see: at 305 rows
the planner picks a sequential scan and both settings give 5 rows.

**Why this shape**: hidden rows at distance 0 guarantee every candidate from the first
HNSW scan is hidden, so with iterative scan off the scan ends with an empty result
after the filter; with it on the scan keeps expanding until it finds the 5 visible
rows. Unrelated visible text keeps them outside the first `ef_search` window.

**Alternatives considered**:
- Hidden text "similar but not identical" (`"vault ledger reconciliation entry {i}"`):
  non-deterministic distances; in spot checks the counts varied run to run.
- Rely on the existing 300-row setup: the planner uses a sequential scan there (the
  situation #27 was filed for).

## R3. Asserting the plan, not assuming it (FR-001, SC-003)

**Decision**: the test asserts `EXPLAIN` output for the store's query shape contains
`Index Scan using ..._embedding_hnsw_idx` and not `Seq Scan`. If a planner choice ever
makes the forced setup fall back to a scan, the test fails loudly rather than passing
vacuously.

## R4. Old pgvector without iterative scan (FR-006)

**Decision**: read `pg_extension.extversion` first; if `(major, minor) < (0, 8)` skip
with a reason naming the requirement (same version gate the store uses in
`_ensure_schema`). The test is written against the real service; no mocking.

## R5. Scope (FR-005)

Only `tests/test_pgvector.py` changes: one new test (and its docstring reference in
the existing test). No production code, no schema change, no new dependency.
