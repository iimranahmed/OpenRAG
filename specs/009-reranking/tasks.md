---
description: "Task list for 009-reranking (issue #10)"
---

# Tasks: Reranking of Retrieved Chunks

**Input**: `specs/009-reranking/` ([plan](./plan.md), [spec](./spec.md), [research](./research.md), [data-model](./data-model.md), [quickstart](./quickstart.md))

**Tests**: MANDATORY (constitution, Principle III); written first and failing before
each implementation task.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1 (reranker reorders + caps), US2 (permissions hold)

---

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` on `009-reranking` and record a green baseline

---

## Phase 2: User Story 1 - A reranker narrows the candidate set to the best passages (Priority: P1) 🎯

**Goal**: a configured reranker reorders the fused candidates and caps at
`rerank_top_k`; with none configured, behaviour is unchanged (FR-001..FR-003).

**Independent Test**: fake reranker returns a reversed order → the retriever returns
that order capped at `rerank_top_k`; no reranker → the fusion result as today.

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T002 [P] [US1] Unit tests `tests/test_reranker.py`: request body shape (`model`, `query`, `documents`, `top_n`); results reordered by `relevance_score`; unknown `index` ignored; fewer results than `top_k` returned as-is; non-2xx → `RerankError` naming the reranker; malformed body → `RerankError`; empty input → no call; injected httpx mock transport (FR-001, FR-006)
- [X] T003 [P] [US1] Retriever tests in `tests/test_vector_and_hybrid.py`: with a fake reranker the results follow its order and are capped at `rerank_top_k`; without one the results are unchanged; `rerank_top_k` > candidates → all capped at candidate count; empty candidates → reranker not called (FR-002, FR-003)

### Implementation for User Story 1

- [X] T004 [US1] `src/openrag/core/config.py`: `RerankerConfig(ModelConfig)` with `provider="openai"`, `model="bge-reranker-v2-m3"`, `base_url`, `api_key_env`; `OpenRAGConfig.reranker: RerankerConfig | None = None` (research R3)
- [X] T005 [US1] New `src/openrag/retrieval/reranker.py`: `RerankError`, `OpenAICompatibleReranker.rerank` (research R2), `build_reranker(config)`; export in `retrieval/__init__.py`. T002 passes
- [X] T006 [US1] `src/openrag/retrieval/hybrid.py`: optional `reranker`/`rerank_top_k`; apply after fusion (research R1); `api/app.py`: build it from config and pass it. T003 passes

---

## Phase 3: User Story 2 - Permissions still hold through the reranker (Priority: P1)

**Goal**: the reranker only sees (and can only return) chunks the caller may see (FR-004).

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [X] T007 [P] [US2] In `tests/test_vector_and_hybrid.py`: with a spy reranker and a restricted source, an outsider's results contain no restricted chunk, and the spy's inputs are exactly the outsider's visible candidates (FR-004)

### Implementation for User Story 2

- [X] T008 [US2] No code change expected (the reranker receives the retriever's filtered output and returns a subset); confirm T007 passes

---

## Phase 4: Polish

- [X] T009 [P] `openrag.yaml.example`: replace the unimplemented `local` reranker with a commented OpenAI-compatible block (off by default); README: reranker section (FR-007)
- [X] T010 Final gate: `ruff check src tests`, `ruff format --check src tests`, `mypy src`, `make test` (no DB needed for this feature); commit, open PR with `Closes #10`

---

## Dependencies

T001 → T002/T003 → T004 → T005 → T006 → T007 → T008 → T009 → T010.
