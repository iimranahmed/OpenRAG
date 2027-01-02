# Research: Reranking of Retrieved Chunks

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-30

No `NEEDS CLARIFICATION` items. Facts checked on `main` (d4d479d).

## R1. Where the reranker sits (FR-002, FR-003)

**Decision**: `HybridRetriever` gains optional `reranker: Reranker | None` and
`rerank_top_k: int`. When a reranker is set, `search()` takes the fused result list
(capped to `rerank_top_k` after reranking) and returns the reranker's ordering.

**Rationale**: the protocol (`core/interfaces.py::Reranker.rerank(query, chunks, top_k)`)
and `RetrievalConfig.rerank_top_k` already exist; the retriever is the one place that
owns the fused list. Adding it there means every caller (API `/v1/search`, tests)
benefits without a new code path.

**Alternatives considered**: reranking inside each store — wrong layer, each store
returns its own ranking; a separate pipeline object — more surface for one step.

## R2. The provider adapter (FR-001, FR-006)

**Decision**: new `src/openrag/retrieval/reranker.py`,
`OpenAICompatibleReranker(model, base_url, api_key, client=None)` implementing
`rerank(query, chunks, top_k)`:
- `POST {base_url}/rerank` with `{"model", "query", "documents": [content...], "top_n": top_k}`.
- Response `{"results": [{"index": i, "relevance_score": s}, ...]}` → reorder the
  candidate `ScoredChunk`s by score, keep `top_k`; unknown indices are ignored.
- Non-2xx or a malformed body raises `RerankError` naming the reranker (FR-005) —
  no silent fallback to the fused order.
- `httpx.AsyncClient` can be injected with a mock transport, so no test touches the
  network (same pattern as `OpenAICompatibleEmbedder`).

**Rationale**: mirrors the embedder/LLM adapters; the base URL/key come from config
(`reranker:` block already in `openrag.yaml.example`); no new dependency.

## R3. Configuration (FR-003, FR-007)

**Decision**: `OpenRAGConfig.reranker` stays `ModelConfig | None = None` (off by
default). A new `build_reranker(config: ModelConfig | None) -> Reranker | None` in
`indexing/factory.py` (or `retrieval/reranker.py`) returns `None` when unset. Config
fields used: `model`, `base_url`, `api_key_env` (add the last two to `ModelConfig`
or a small `RerankerConfig(ModelConfig)`); `provider` names the adapter (only
`openai` is implemented; unknown provider → `ValueError`, same as `build_embedder`).

**Rationale**: `openrag.yaml.example` already has `reranker: {provider: local, model:
bge-reranker-v2-m3}` — a `local` provider is NOT implemented, so the example must be
updated to an OpenAI-compatible block and say it is optional and off unless set
(FR-007). Leaving `reranker: null` (the default) keeps today's behaviour (SC-002).

## R4. Permissions (FR-004)

**Decision**: the reranker only ever receives the `ScoredChunk`s the retriever
already got from permission-filtered searchers (ADR 0002); it returns only a subset
of those same chunks (never new ones). Tests: an outsider's search with a reranker
on contains no restricted chunk, and a spy reranker sees only the caller-visible
candidates.

**Rationale**: Principle I — no new path to hidden content; the reranker cannot
introduce a chunk it was not given because it returns indices into the input list.

## R5. Errors and edge cases (FR-005)

- Empty candidates → return `[]` without calling the reranker.
- `rerank_top_k` larger than the candidate count → the reranker sees all candidates;
  the cap is the smaller of the two.
- Reranker error → `RerankError` (an exception with a clear message naming the
  reranker/endpoint); `POST /v1/search` maps it to **502** with the message as
  `detail`, not a partial list and not a bare 500.
- Fewer results than `rerank_top_k` → return what the reranker returned.

## R6. How it is tested (FR-006)

- Unit (`tests/test_reranker.py`): request body shape, score ordering, index
  filtering, top_k cap, malformed reply → `RerankError`, injected mock transport.
- Retriever (`tests/test_vector_and_hybrid.py`): fake reranker reorders results;
  no reranker → unchanged; permission filtering unchanged with a reranker on;
  empty candidates → no call.
- No integration/DB change: the reranker works on the retriever's output, and the
  existing pgvector tests cover the stores. (No `OPENRAG_TEST_PG_URL` needed.)
