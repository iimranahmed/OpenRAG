# Implementation Plan: Detect an Embedding Model Change

**Branch**: `005-embedding-model-check` | **Date**: 2026-12-29 | **Spec**: [spec.md](./spec.md) | **Issue**: [#22](https://github.com/iimranahmed/OpenRAG/issues/22)

## Summary
Record the embedder's identity (`hash` or `<provider>/<model>`) as a comment on the
chunk table's `embedding` column when the table is created; at startup refuse a table
whose record differs from the configured embedder, and warn (without writing) for tables
created before the record existed. See [research.md](./research.md).

## Technical Context
**Language/Version**: Python ≥ 3.11 · **Dependencies**: existing (psycopg, pgvector) ·
**Storage**: PostgreSQL + pgvector; one column comment on new tables, no data change ·
**Testing**: pytest; pgvector integration tests · **Constraints**: startup check-only;
error names both models and how to rebuild · **Scale/Scope**: `core/interfaces.py`,
two embedders, `indexing/factory.py`, `indexing/pgvector.py`, README, ADR 0005 note.

## Constitution Check
| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware | Unaffected. | ✅ |
| II. Pluggable | Identity on the `Embedder` protocol; every embedder provides one. | ✅ |
| III. Test-First, real deps | Tests first against real pgvector. | ✅ |
| IV. Check-Only Startup | Existing tables only read; the record is written only at table creation; old tables warned, not modified (clarified B). | ✅ |
| V. Simplicity/Honesty | Same pattern as the text-search marker; explicit warning when it can't verify. | ✅ |
| Workflow | No project-wide decision change (ADR 0005 extended by a note). | ✅ |

**Gate: PASS.** Post-design: PASS.

## Project Structure
```text
src/openrag/core/interfaces.py        # Embedder.identity
src/openrag/embeddings/hashing.py     # identity = "hash"
src/openrag/embeddings/openai_compat.py  # provider arg; identity = "<provider>/<model>"
src/openrag/indexing/factory.py       # pass provider
src/openrag/indexing/pgvector.py      # record on create; check / warn on open
tests/test_embeddings.py, tests/test_pgvector.py
README.md, docs/adr/0005-check-only-startup-rebuild-by-resync.md
```

## Rollout
No breaking change: existing tables start with a warning until rebuilt (e.g. when #32
switches to Ollama embeddings). Overlaps with open PR #31 only in unrelated files.
