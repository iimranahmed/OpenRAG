# Feature Specification: Reranking of Retrieved Chunks

**Feature Branch**: `009-reranking`

**Created**: 2026-12-30

**Status**: Draft

**Input**: User description: "Issue #10 — Reranking of retrieved chunks. Add a cross-encoder reranker after hybrid fusion to pick the best passages for generation. The Reranker protocol exists in src/openrag/core/interfaces.py but nothing implements or wires it; RetrievalConfig.rerank_top_k exists (default 8) but is unused; openrag.yaml.example has a reranker block that is ignored. Short name: reranking."

**Tracking**: [#10](https://github.com/iimranahmed/OpenRAG/issues/10)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A reranker narrows the candidate set to the best passages (Priority: P1)

An operator configures a reranker after hybrid retrieval. Search returns the fused
candidate list ordered by how well a rerank model scores each query-passage pair, not
only by the fusion rank, trimmed to the configured `rerank_top_k`.

**Why this priority**: The RRF fusion uses ranks only; a cross-encoder that reads the
query and passage together picks better passages for answer generation (F1.5) and
sharper top-k results. It is the whole feature.

**Independent Test**: with a configured reranker, search a corpus and confirm the
returned order follows the reranker's scores and the count is capped at `rerank_top_k`.

**Acceptance Scenarios**:

1. **Given** a reranker is configured and enabled, **When** a caller searches,
   **Then** results are reordered by the reranker's score and limited to `rerank_top_k`.
2. **Given** no reranker is configured (the default), **When** a caller searches,
   **Then** behaviour is identical to today — fusion result order, no extra call.

### User Story 2 - Permissions still hold through the reranker (Priority: P1)

A reranker only ever sees chunks the caller may see; it never introduces or returns a
hidden chunk. The permission filter stays in the store query (ADR 0002).

**Why this priority**: Constitution Principle I — the reranker must not become a side
channel for invisible content.

**Independent Test**: with a reranker wired in, an outsider's search returns no
restricted chunk, and the reranker is never given one (checked on its inputs).

**Acceptance Scenarios**:

1. **Given** a restricted source and a reranker enabled, **When** an outsider
   searches, **Then** no restricted chunk appears before or after reranking.
2. **Given** the same, **When** the reranker is called, **Then** it receives only the
   chunks the caller's fusion result contained.

### Edge Cases

- **Reranker returns fewer than `rerank_top_k` chunks**: return what it returned;
  never pad with dropped chunks.
- **Reranker returns ids not in the candidates**: ignored (it can only reorder the
  candidates it was given).
- **Reranker fails (network, bad response)**: the search fails loudly with a clear
  error, not silently falling back to an unranked list (constitution Principle V);
  a fallback would hide a broken configuration.
- **Empty candidate list**: no reranker call, empty result.
- **`rerank_top_k` larger than the candidate count**: cap at the candidate count.
- **Reranker disabled / not configured**: current behaviour, unchanged.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A reranker implementation MUST exist for an OpenAI-compatible
  `/rerank`-style API (the only provider), selected by configuration, built like the
  embedder/LLM adapters (lazy, no key required at startup).
- **FR-002**: When a reranker is configured, the retriever MUST pass the fused
  candidates to it and return its ranking, limited to `RetrievalConfig.rerank_top_k`
  (default 8).
- **FR-003**: When no reranker is configured, behaviour MUST be unchanged (no
  reranker call, current results).
- **FR-004**: The reranker MUST only receive chunks the caller's permission-filtered
  retrieval already returned; it MUST NOT be a path that exposes hidden content
  (Principle I).
- **FR-005**: A reranker failure MUST surface as a clear error naming the reranker,
  never a silent fallback.
- **FR-006**: The reranker adapter MUST be testable without network (injected httpx
  transport), and the retriever behaviour tested with a fake reranker.
- **FR-007**: `openrag.yaml.example` and the README MUST describe the reranker block
  as live (currently ignored), with the default off.

### Key Entities

- **Reranker**: the `Reranker` protocol (existing) — `rerank(query, chunks, top_k)`.
- **Reranker configuration**: `reranker: {provider, model, base_url, api_key_env}` and
  `retrieval.rerank_top_k`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: With a reranker configured, results follow the reranker's ordering and
  are capped at `rerank_top_k` — 0 exceptions.
- **SC-002**: With no reranker configured, the existing search test suite passes
  unchanged (0 changed results).
- **SC-003**: An outsider's search with a reranker enabled returns 0 restricted chunks.
- **SC-004**: A reranker error returns a clear error (not a silent fallback) — 1 test.

## Assumptions

- The reranker is optional and off by default (no new dependency; tests need none).
- The only provider implemented is an OpenAI-compatible rerank endpoint
  (`POST /rerank` with `{model, query, documents}` → `results` with `index`/`score`),
  built like `OpenAICompatibleEmbedder`. Local cross-encoder models are out of scope.
- The reranker sits after `HybridRetriever` fusion, before any answer generation.
- No schema, store or config migration: the `reranker` block and `rerank_top_k`
  already exist in config and are currently ignored.
