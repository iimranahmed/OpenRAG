# Research: Drop the Unused ACL GIN Indexes

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-30

No `NEEDS CLARIFICATION` items. Measurements taken on `main` (d4d479d) against a real
`pgvector/pgvector:pg16` container (pgvector 1.0.0), 20,000 chunk rows.

## R1. Drop the indexes, or restructure the predicate? (#26; FR-001, FR-004)

**Decision**: drop the two indexes and their startup check. Do not restructure the
permission predicate.

**Measurements** (20,000 rows, 500 users, 50 groups; the production predicate
`acl_public OR %(user)s = ANY (acl_users) OR acl_groups && %(groups)s::text[]`):

| Query | Plan | Time |
|---|---|---|
| Vector (ACL + ORDER BY `embedding <=> q` LIMIT 10) | Index Scan on the HNSW index, ACL as `Filter:`, 34 rows removed by filter | 1.3 ms |
| Keyword, common terms (matches ~1/3 of rows) | Seq Scan, `tsv @@ ...` in `Filter:` | 6.4 ms |
| Keyword, selective term | Bitmap Index Scan on the `tsv` GIN index; ACL as `Filter:` | 1.5 ms |

Neither ACL GIN index appears in any plan. The permission predicate is an `OR` chain
whose disjuncts include an unindexed boolean and an array operation the planner does
not turn into a GIN lookup here, so the ACL indexes are never chosen; the `tsv` GIN
index, which is a leading condition in the keyword query, is used as expected.

**Rationale**: dropping the indexes removes real write cost (two GIN index
maintenance per row on every upsert) and two startup-warning names, with no change to
what any query returns. Restructuring the predicate (e.g. `acl_users @> ARRAY[user]`) to
make the indexes usable would change the enforced SQL, touch every security test, and
still leave vector search ordering driven by HNSW; the measurement says there is
nothing to win for vector search and the keyword cost that matters is the `tsv`/ranking
issue tracked separately in #15.

**Alternatives considered**:
- Restructure the predicate so the ACL indexes can be used — bigger change, touches the
  security-critical clause, and #15 (keyword ranking on large tables) is the real
  keyword-cost fix.
- Keep the indexes "in case they help" — no plan uses them, and they cost writes.

## R2. What changes in `PgVectorStore` (#26; FR-001..FR-003, FR-005)

**Decision**:
- `_CREATE_TABLE`: remove the two `CREATE INDEX ... USING gin (acl_users|acl_groups)`
  statements and the `{users_idx}` / `{groups_idx}` format args.
- `_ensure_schema` (table creation): stop passing the two index names.
- `_check_existing_table`: remove `{t}_acl_users_idx` and `{t}_acl_groups_idx` from the
  `expected` list, so neither a missing-index warning nor anything else refers to them.
- Nothing else: `_ACL_CLAUSE`, `_COLUMNS`, upsert and both searches are unchanged.

**Rationale**: the change is confined to schema creation and the startup check; the
enforcement path (ADR 0002) is untouched, which is what keeps FR-004 (identical
results) true by construction.

## R3. Existing tables that still have the two indexes (#26; FR-005)

**Decision**: leave them alone. Startup is check-only (ADR 0005); an existing table is
not altered, and the two old indexes simply remain until the operator drops them or
rebuilds the table. Document that in the ADR 0002 note and the README rebuild note.

**Rationale**: matches ADR 0005; no data/schema migration is added for a pure-cost
index that no query uses.

## R4. How it is verified (#26; FR-007)

- Integration tests in `tests/test_pgvector.py` against the real database:
  - a new table's `pg_indexes` has no ACL GIN indexes and still has the document_id,
    HNSW and `tsv` indexes;
  - dropping a retained index (the HNSW one) still logs the missing-index warning; the
    ACL names never appear;
  - a table created before this change (ACL indexes present) still opens cleanly and
    keeps its indexes (check-only);
  - the existing ACL visibility tests (restricted source hidden from outsiders, members
    see the same results as public, hidden rows don't shrink visible results) keep
    passing unchanged — they are the FR-004 evidence.
- No unit-test change: index names only exist in Postgres.

## R5. Record the decision (#26; FR-006)

**Decision**: amend ADR 0002 (permission enforced in the store query) with a short
note: the two ACL GIN indexes are not created because the permission predicate is never
index-driven in the current query shape; a future reader should not add them back
without measuring. No new ADR: the enforcement decision does not change, only an
index that never served it is removed.
