# Implementation Plan: Drop the Unused ACL GIN Indexes

**Branch**: `007-drop-unused-acl-indexes` | **Date**: 2026-12-30 | **Spec**: [spec.md](./spec.md) | **Issue**: [#26](https://github.com/iimranahmed/OpenRAG/issues/26)

## Summary

Stop creating and checking the two ACL GIN indexes (`acl_users`, `acl_groups`) in
`PgVectorStore`: the permission predicate in the query never uses them (measured, see
[research.md](./research.md) R1), they cost write time, and the startup check warns
about them when they are missing. The permission filter itself is unchanged, so search
results are identical for every caller. Existing tables keep their old indexes
(startup stays check-only, ADR 0005); ADR 0002 records the decision.

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: existing (psycopg, pgvector); no new dependencies

**Storage**: PostgreSQL + pgvector; the created chunk table no longer has the two ACL
GIN indexes; no change to rows, columns or the permission predicate

**Testing**: pytest; pgvector integration tests (`tests/test_pgvector.py`); the
existing ACL visibility tests are the evidence that results do not change

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package

**Performance Goals**: two fewer GIN indexes to maintain on every upsert; no measurable
change to search latency

**Constraints**: the permission `WHERE` clause stays byte-for-byte the same; startup
never alters an existing table; no migration

**Scale/Scope**: `src/openrag/indexing/pgvector.py` only, plus `docs/adr/0002-*.md`,
README rebuild note, and `tests/test_pgvector.py`

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | The ACL `WHERE` clause is unchanged; hidden content stays hidden. Existing ACL visibility tests keep running against real pgvector (FR-004). | ✅ |
| II. Source-Aware, Pluggable Components | Postgres-store detail only; no protocol or caller change. | ✅ |
| III. Test-First, Against Real Dependencies | Tests first against real pgvector; index names only exist in Postgres. | ✅ |
| IV. Check-Only Startup | Existing tables are not altered; old indexes stay until dropped or rebuilt (ADR 0005). | ✅ |
| V. Simplicity and Honesty | Deletes two indexes and their startup check; ADR 0002 says why so they are not re-added. | ✅ |
| Workflow | Amends ADR 0002 with a note (enforcement decision unchanged), no new ADR. PR closes #26. | ✅ |

**Gate result: PASS.** **Post-design re-check: PASS.**

## Project Structure

### Documentation (this feature)

```text
specs/007-drop-unused-acl-indexes/
├── spec.md, plan.md, research.md, data-model.md, quickstart.md
├── checklists/requirements.md
└── tasks.md
```

### Source Code

```text
src/openrag/indexing/pgvector.py   # _CREATE_TABLE, _ensure_schema, _check_existing_table
tests/test_pgvector.py             # new index tests; existing ACL tests unchanged
docs/adr/0002-enforce-permissions-in-the-store-query.md  # note the decision
README.md                          # rebuild note mentions the dropped indexes
```

## Rollout

No breaking change. New tables simply have two fewer indexes. Tables built before this
change keep the two unused indexes until dropped by hand or rebuilt; nothing reads
them, so leaving them is harmless.
