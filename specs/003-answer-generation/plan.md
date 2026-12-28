# Implementation Plan: Answer Generation with Citations

**Branch**: `003-answer-generation` | **Date**: 2026-12-28 | **Spec**: [spec.md](./spec.md) | **Issue**: [#3](https://github.com/iimranahmed/OpenRAG/issues/3)

## Summary

Implement `POST /v1/query`: retrieve passages for the question as the caller (existing
permission-aware hybrid retriever), group them by document, number the documents, and
ask the configured language model to answer only from them with `[n]` markers (or reply
`NO_ANSWER`). Post-process the reply so every marker maps to a cited document that was
actually in the prompt. Two provider adapters behind the existing `LLM` protocol:
Anthropic (official SDK, refusal fallbacks on, no `temperature`) and any
OpenAI-compatible endpoint. No key is needed for tests (fake LLM); without credentials
`/v1/query` returns 503 while search keeps working; `stream: true` is rejected (#30).
See [research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: FastAPI, pydantic (existing); `anthropic` ≥ 2.25, < 3 (new optional extra `openrag[anthropic]`, also in the Docker image); httpx (existing) for OpenAI-compatible endpoints

**Storage**: PostgreSQL + pgvector; no schema change (chunk metadata JSON gains keys)

**Testing**: pytest; fake LLM for all answer-flow tests; adapters tested with a patched SDK call and `httpx.MockTransport`; one end-to-end API test on real pgvector; no network

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package `src/openrag`

**Performance Goals**: typical answer < 10 s with a configured model (SC-006); the non-model part (retrieval + prompt + citations) well under 1 s

**Constraints**: nothing the caller can't see reaches the model; no API key needed to develop/test; bounded failure time (timeout 30 s × 1 retry); never send `temperature` to Anthropic

**Scale/Scope**: new `generation` package (~6 modules), config additions, chunker metadata, `/v1/query` endpoint, ADR 0010, README; tests across unit, API and pgvector suites

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | Only `ScoredChunk`s from the permission-aware retriever (run as the caller) enter the prompt; tests capture the exact prompt and prove restricted text never reaches the model, answer or citations (in-memory and pgvector). | ✅ |
| II. Source-Aware, Pluggable Components | Providers sit behind the existing `LLM` protocol; selection is config-only (`llm.provider`). | ✅ |
| III. Test-First, Against Real Dependencies | Tests first per story; the store is exercised against real pgvector end to end. The model itself is faked in tests (no key/network, as the constitution's Technical Constraints require); adapters are tested at their HTTP/SDK boundary. | ✅ |
| IV. Check-Only Startup; Rebuild by Re-Sync | No schema change; startup doesn't contact the provider. New chunk metadata appears on re-sync (documented). | ✅ |
| V. Simplicity and Honesty | Plain prompt + post-processing, no framework; README corrected ("supports streaming" removed); clear errors for every failure. | ✅ |
| Technical constraints | Models provider-agnostic and configured, never hard-coded; no API key needed for dev/tests; secrets from env (or `ant` profile). | ✅ |
| Workflow: ADR for project-wide decisions | ADR 0010 (prompt/citation contract, what may reach the model, provider adapters). | ✅ planned |

**Gate result: PASS** (no violations; Complexity Tracking not needed).

**Post-design re-check**: the contract guarantees match FR-003/FR-006; error table
covers FR-012..FR-014; no schema change. **PASS.**

## Project Structure

### Documentation (this feature)

```text
specs/003-answer-generation/
├── spec.md
├── plan.md              # This file
├── research.md          # R1–R11
├── data-model.md        # Request/Answer/Citation rules, chunk metadata, llm/generation config
├── quickstart.md
├── contracts/
│   └── query-api.md     # POST /v1/query request, responses, errors, guarantees
├── checklists/
│   └── requirements.md
└── tasks.md             # Next: /speckit-tasks
```

### Source Code (repository root)

```text
src/openrag/
├── generation/
│   ├── __init__.py          # exports Answerer, build_llm, errors
│   ├── errors.py            # LLMNotConfigured, LLMTimeout, LLMUnavailable, LLMRefused
│   ├── prompt.py            # SYSTEM_PROMPT, group-by-document numbering, user message
│   ├── citations.py         # marker parsing, invalid-marker removal, renumbering, Citation list
│   ├── answerer.py          # Answerer: retrieve → filter → select → prompt → LLM → Answer
│   ├── llm_anthropic.py     # AnthropicLLM (anthropic SDK, lazy client, error mapping)
│   ├── llm_openai.py        # OpenAICompatibleLLM (httpx /chat/completions)
│   └── factory.py           # build_llm(ModelConfig)
├── core/
│   ├── config.py            # ModelConfig fields; GenerationConfig
│   └── models.py            # QueryRequest limits (moved/tightened) if needed
├── chunking/text.py         # chunk metadata: title, url, source, source_name
└── api/app.py               # /v1/query wiring and error mapping

tests/
├── conftest.py              # FakeLLM (scripted replies, records prompts)
├── test_prompt_citations.py # numbering, markers, renumbering, NO_ANSWER, injection framing
├── test_answerer.py         # flow, permissions (captured prompt), sources filter, passage limits
├── test_llm_adapters.py     # Anthropic (patched SDK) and OpenAI-compatible (MockTransport)
├── test_api.py              # /v1/query responses and every error status
├── test_chunking.py         # new chunk metadata
└── test_pgvector.py         # end-to-end /v1/query on real pgvector (fake LLM)

docs/adr/0010-answer-generation.md   # new ADR; index in docs/adr/README.md
pyproject.toml, deploy/Dockerfile    # `anthropic` extra; image installs it
openrag.yaml.example, .env.example   # llm/generation settings; key comments
README.md                            # /v1/query usage, setup, streaming claim corrected, upgrade note
docs/feature-breakdown.md            # F1.5 status
```

**Structure Decision**: one new package `src/openrag/generation/` (it already exists
as an empty placeholder), plus edits in config, chunker and API.

## Rollout notes

- No breaking change. `/v1/query` goes from 501 to working when credentials exist, 503
  otherwise. Re-sync sources so citations get titles and links from the new chunk
  metadata (older chunks fall back to breadcrumb title, no link).
- Install the extra (`pip install -e ".[anthropic]"`) for local runs; the Docker image
  includes it and reads `ANTHROPIC_API_KEY` from `.env`.
