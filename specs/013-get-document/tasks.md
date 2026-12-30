---
description: "Task list for 013-get-document"
---

# Tasks: Fetch a Document and Its Chunks

**Input**: `specs/013-get-document/` ([plan](./plan.md), [spec](./spec.md), [research](./research.md), [data-model](./data-model.md), [quickstart](./quickstart.md))

**Tests**: MANDATORY (constitution, Principle III); written first and failing.

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` on `013-get-document` for a green baseline

## Phase 2: US1 - fetch a visible document, 404 for hidden/unknown

### Tests (write first) ⚠️

- [X] T002 [US1] `tests/test_api.py`: public doc → 200 with chunks ordered by position; unknown id → 404; id with `/` and `:` resolves; existing routes/schema unchanged plus the new path
- [X] T003 [US1] `tests/test_api.py`: restricted doc → 404 for an outsider and for anonymous, 200 for a member (same 404 body as unknown) (FR-002)
- [X] T004 [US1] `tests/test_vector_and_hybrid.py` + `tests/test_pgvector.py`: `document_chunks` filters by ACL and orders by position (real pgvector in the integration test) (FR-003)

### Implementation

- [X] T005 [US1] `core/interfaces.py`: `ChunkStore.document_chunks(document_id, principal)`; implement in both in-memory stores and `PgVectorStore` (SQL + `_ACL_CLAUSE`) (research R1)
- [X] T006 [US1] `api/app.py`: `GET /v1/documents/{document_id:path}` → `{id, chunks}` or 404 when none visible (research R2-R4). T002-T004 pass

## Phase 3: Polish

- [X] T007 README API table + feature breakdown: the row is implemented
- [X] T008 Final gate: ruff, ruff format --check, mypy, pytest (unit + integration 3x); commit, open PR

## Dependencies

T001 → T002/T003/T004 → T005 → T006 → T007 → T008.
