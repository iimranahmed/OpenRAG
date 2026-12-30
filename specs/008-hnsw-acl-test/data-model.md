# Data Model: Test Hidden Rows Don't Shrink Results Through the HNSW Index Path

No production model changes. The test fixture data:

## Test chunks (temporary table, dropped after the test)

| Group | Count | Content | ACL |
|---|---|---|---|
| hidden `h{i}` | 200 | `"ledger reconciliation"` (identical to the query → distance 0) | `groups={"payments"}` |
| visible `v{i}` | 5 | `"banana doc {i}"` (unrelated to the query) | `public=True` |

## Store settings used by the test

| Setting | Value | Where |
|---|---|---|
| `ef_search` | 10 | `PgVectorStore(..., ef_search=10)` |
| `enable_seqscan` | `off` | DSN option `?options=-c%20enable_seqscan%3Doff` (session-wide for the test's pool connections) |
| `hnsw.iterative_scan` | `relaxed_order` (store default on pgvector ≥ 0.8) | set by `_configure` |
| caller | `Principal(user_id="bob")` | outside `payments` |

## Expected outcomes

| `hnsw.iterative_scan` | Visible rows returned for `top_k=5` |
|---|---|
| `relaxed_order` | 5 (all of `v0..v4`) |
| `off` | 0 — the test must fail when run with this setting (FR-003) |
