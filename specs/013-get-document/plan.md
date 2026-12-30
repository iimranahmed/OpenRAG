# Implementation Plan: Fetch a Document and Its Chunks

**Branch**: `013-get-document` | **Date**: 2026-12-30 | **Spec**: [spec.md](./spec.md)

## Summary

Add `ChunkStore.document_chunks(document_id, principal)` (ACL filter in the store query,
position order) and `GET /v1/documents/{document_id:path}` returning
`{id, chunks}` for the caller-visible chunks, or 404 (same as unknown) when none are
visible. No new dependency, no schema change.

## Technical Context

**Language/Version**: Python ≥ 3.11 · **Dependencies**: existing (FastAPI, psycopg) ·
**Storage**: read-only query on the existing `document_id` index · **Testing**: pytest
(unit + one pgvector integration test) · **Constraints**: ACL filter in the store query;
no existence leak; existing routes unchanged · **Scale/Scope**:
`core/interfaces.py`, `indexing/memory.py`, `indexing/vector_memory.py`,
`indexing/pgvector.py`, `api/app.py`, tests, README (mark the row implemented).

## Constitution Check

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | ACL clause in the store query; 404 (not 403) for a hidden document — no existence leak. | ✅ |
| II. Source-Aware, Pluggable Components | New `ChunkStore` method implemented by every store; the API calls only the protocol. | ✅ |
| III. Test-First, Real Dependencies | Tests first; pgvector path against the real database. | ✅ |
| IV. Check-Only Startup | No schema/startup change. | ✅ |
| V. Simplicity and Honesty | Read-only endpoint; README row moves from "listed" to implemented. | ✅ |
| Workflow | Feature-level; no ADR. | ✅ |

**Gate: PASS.** Post-design: PASS.

## Project Structure

```text
src/openrag/core/interfaces.py        # ChunkStore.document_chunks
src/openrag/indexing/memory.py        # document_chunks
src/openrag/indexing/vector_memory.py # document_chunks
src/openrag/indexing/pgvector.py      # document_chunks (SQL + _ACL_CLAUSE)
src/openrag/api/app.py                # GET /v1/documents/{document_id:path}
tests/test_api.py, tests/test_vector_and_hybrid.py, tests/test_pgvector.py
README.md, docs/feature-breakdown.md
```
