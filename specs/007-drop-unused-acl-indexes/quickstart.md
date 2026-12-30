# Quickstart: Drop the Unused ACL GIN Indexes

## What changes for an operator

Nothing to configure. A newly created chunk table no longer has the two ACL GIN
indexes, and startup no longer warns about them. Search behaves exactly as before.

## Verify locally

```bash
# 1. Fresh table: no ACL GIN indexes, retained ones present
docker compose -f deploy/docker-compose.yml up -d --wait postgres
docker compose -f deploy/docker-compose.yml exec postgres psql -U openrag -c \
  "SELECT indexname FROM pg_indexes WHERE tablename = 'openrag_chunks' ORDER BY 1;"
# expect only: openrag_chunks_document_id_idx
#              openrag_chunks_embedding_hnsw_idx
#              openrag_chunks_tsv_idx
#              openrag_chunks_pkey

# 2. A table built by an older version keeps its ACL indexes (check-only startup)
#    -> they stay until you drop them or rebuild the table
```

## Existing tables

The two old indexes are unused but harmless. To reclaim the space:

```sql
DROP INDEX IF EXISTS openrag_chunks_acl_users_idx;
DROP INDEX IF EXISTS openrag_chunks_acl_groups_idx;
```

or rebuild the table (drop and sync again), which is the standard path for any schema
mismatch (ADR 0005).

## What to check in the tests

```bash
OPENRAG_TEST_PG_URL=postgresql://postgres:test@localhost:55432/postgres pytest -q tests/test_pgvector.py
```

- a new table has no `acl_users`/`acl_groups` GIN indexes and still has the retained
  ones
- a missing retained index (e.g. the HNSW one) still logs its warning and never
  mentions the ACL names
- an existing table with the old ACL indexes opens cleanly and keeps them
- the ACL visibility tests (restricted source hidden, members see the same results,
  hidden rows don't shrink visible results) still pass
