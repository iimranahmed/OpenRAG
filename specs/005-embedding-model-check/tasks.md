---

description: "Task list for 005-embedding-model-check (issue #22)"
---

# Tasks: Detect an Embedding Model Change

**Input**: `specs/005-embedding-model-check/` ([plan](./plan.md), [spec](./spec.md), [research](./research.md), [data-model](./data-model.md))

**Tests**: MANDATORY (constitution, Principle III); written first, against real pgvector.

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` and `make test-integration` on `005-embedding-model-check` (Makefile) for a green baseline

## Phase 2: Foundational

- [X] T002 [P] Write failing tests in tests/test_embeddings.py: `HashEmbedder(...).identity == "hash"`; `OpenAICompatibleEmbedder(model="m", dimensions=8).identity == "openai/m"` and with `provider="azure"` → `"azure/m"`; `build_embedder` passes the configured provider; identity ignores base URL and key (`data-model.md` Embedder.identity)
- [X] T003 Add `identity: str` to the `Embedder` protocol in src/openrag/core/interfaces.py and implement it in src/openrag/embeddings/hashing.py and src/openrag/embeddings/openai_compat.py (new `provider` argument, default `openai`), passing `config.provider` from src/openrag/indexing/factory.py, per `data-model.md` Embedder.identity. T002 passes

## Phase 3: User Story 1 - Changing the embedding model is caught at startup (P1) 🎯

### Tests (write first) ⚠️

- [X] T004 [P] [US1] Integration tests in tests/test_pgvector.py: a new table's `embedding` column comment is `openrag:embedder=<identity>`; reopening with the same embedder starts with no warning; reopening with a different model of the same size (a test embedder with identity `openai/other`) raises `SchemaMismatchError` naming both identities and the rebuild hint; a provider change with the same model name raises too; size and model both changed → one error naming both (FR-001..FR-004; `data-model.md` Index model record)

### Implementation

- [X] T005 [US1] In src/openrag/indexing/pgvector.py write `COMMENT ON COLUMN {table}.embedding IS 'openrag:embedder=<identity>'` in the table-creation transaction, and in `_check_existing_table` compare it with `embedder.identity` per research R3 (`data-model.md` Startup outcomes). T004 passes; run `make lint typecheck test` and `make test-integration`

## Phase 4: User Story 2 - Indexes built before this feature (P2)

### Tests (write first) ⚠️

- [X] T006 [P] [US2] Integration test in tests/test_pgvector.py: a table whose `embedding` column has no record (comment removed to simulate an older index) opens successfully, logs one warning naming the table and the rebuild steps, and still has no comment afterwards (FR-005)

### Implementation

- [X] T007 [US2] In src/openrag/indexing/pgvector.py log the warning for a missing record and write nothing (research R3, clarified option B). T006 passes

## Phase 5: Polish

- [X] T008 [P] README.md rebuild note: model changes are detected for indexes built from now on; older ones warn until rebuilt. docs/adr/0005-check-only-startup-rebuild-by-resync.md: update the "only the size is checked" consequence with a note linking #22 (research R4)
- [ ] T009 Final gate: `make lint typecheck`, `make test`, `make test-integration` three times; open the PR with `Closes #22`, request review from `tushar-karanje` (and `abhinickz` once his invitation is accepted), move the board card to **In review**

## Dependencies
T001 → T002 → T003 → US1 (T004 → T005) → US2 (T006 → T007, same file as T005) → Polish.
