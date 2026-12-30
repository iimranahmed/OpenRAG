# Implementation Plan: Reranking of Retrieved Chunks

**Branch**: `009-reranking` | **Date**: 2026-12-30 | **Spec**: [spec.md](./spec.md) | **Issue**: [#10](https://github.com/iimranahmed/OpenRAG/issues/10)

## Summary

Implement the existing `Reranker` protocol for an OpenAI-compatible `/rerank`
endpoint, wire it into `HybridRetriever` after RRF fusion (capped at
`retrieval.rerank_top_k`), and build it from the `reranker:` config block that today is
ignored. Off by default: when no reranker is configured, behaviour is unchanged. See
[research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: existing (httpx); no new dependencies

**Storage**: none — the reranker reorders the retriever's permission-filtered result

**Testing**: pytest unit tests with an injected httpx mock transport and a fake
reranker; no database or network needed

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package

**Performance Goals**: one HTTP call per search when enabled; none when off

**Constraints**: permissions unchanged (Principle I); failures are explicit (a rerank
error is an error, not a silent fallback); default off

**Scale/Scope**: `core/config.py` (RerankerConfig fields), `retrieval/reranker.py`
(new), `retrieval/hybrid.py` (optional reranker), `api/app.py` (wire), README,
`openrag.yaml.example`, tests

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | The reranker only sees the chunks the permission-filtered retrieval returned, and returns a subset of them by index — no path to hidden content (FR-004). | ✅ |
| II. Source-Aware, Pluggable Components | Implements the existing `Reranker` protocol; built from config like the other model adapters. | ✅ |
| III. Test-First, Against Real Dependencies | Tests first; the adapter tested at the HTTP boundary with a mock transport (the real dependency is an HTTP API, like the LLM adapter in #31). | ✅ |
| IV. Check-Only Startup | No schema or data change. | ✅ |
| V. Simplicity and Honesty | One small adapter + optional step in the retriever; explicit `RerankError`; the example config stops showing an unimplemented `local` provider. | ✅ |
| Workflow | Feature-level choice; no ADR needed (follows the adapter pattern). PR closes #10. | ✅ |

**Gate result: PASS.** **Post-design re-check: PASS.**

## Project Structure

```text
src/openrag/core/config.py        # RerankerConfig (provider, model, base_url, api_key_env)
src/openrag/retrieval/reranker.py # OpenAICompatibleReranker, RerankError, build_reranker
src/openrag/retrieval/hybrid.py   # optional reranker + rerank_top_k
src/openrag/retrieval/__init__.py # export
src/openrag/api/app.py            # build and pass the reranker
tests/test_reranker.py            # new
tests/test_vector_and_hybrid.py   # retriever + permission tests
README.md, openrag.yaml.example
```

## Rollout

Default is `reranker: null` (off): no change for existing deployments. Setting the
`reranker` block turns reranking on for search.
