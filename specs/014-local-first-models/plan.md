# Implementation Plan: Local-First Models

**Branch**: `014-local-first-models` | **Date**: 2026-12-31 | **Spec**: [spec.md](./spec.md)

## Summary

Make a fully local stack the default: answers from `llama3.1:8b` and embeddings from
`nomic-embed-text` (768 dimensions), both served by Ollama on the host, reached through
the existing OpenAI-compatible adapters. Claude stays a configuration-only opt-in. The
work is mostly defaults and error handling: provider-dependent defaults so existing
explicit configurations keep working; one `${OLLAMA_BASE_URL}` that serves Docker and the
host; clear 503s for "server not running" and "model not pulled" on chat and embeddings;
a 300 s answer timeout; and a new `llm.context_tokens` setting that sizes prompts to fit
and turns silent server-side truncation into a clear error. Plus `make models`, a
local-first README, upgrade notes and ADR 0012. See [research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: FastAPI, pydantic, httpx (existing). No new dependency; the
`anthropic` extra stays optional and stays in the Docker image.

**Storage**: PostgreSQL + pgvector; no schema change. The default embedding size changes
from 256 to 768, so a table built with the old default is refused by the existing #22
check until dropped and re-synced (documented).

**Testing**: pytest; adapters tested with `httpx.MockTransport` (connection error,
Ollama/OpenAI 404 bodies, timeouts, `usage` values); config defaults unit-tested; API
status mapping tested with fakes; pgvector integration tests unchanged except for
explicit `hash` embeddings; an autouse guard fails any request to the default model
address. No test needs Ollama or network.

**Target Platform**: developer machines (macOS, Linux) and Linux servers (Docker), with
Ollama running natively on the host.

**Project Type**: Python service (REST API + CLI), single package `src/openrag`.

**Performance Goals**: none new. Answers on a CPU-only machine (40–80 s measured) must
complete within the default timeout.

**Constraints**: startup never contacts a model (Principle IV); no silent fallback
(Principle V); no administrator rights needed for setup.

**Scale/Scope**: ~8 source files, ~6 test files, config/docs/compose/Makefile, one ADR.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | No change to retrieval or prompt contents; only the destination of the caller's retrieved passages changes (now local by default). Existing restricted-text tests keep running with the new defaults made explicit. | ✅ |
| II. Source-Aware, Pluggable Components | Reuses the `LLM` and `Embedder` protocols and existing `openai` adapters; selection stays config-only. | ✅ |
| III. Test-First, Against Real Dependencies | Tests first per story; stores still tested on real pgvector. Models are faked/mocked at the HTTP boundary (Technical Constraints: no key/network for tests). | ✅ |
| IV. Check-Only Startup; Rebuild by Re-Sync | No schema change; startup doesn't contact Ollama; old hash tables are refused by the existing check with the fix named (drop + re-sync). | ✅ |
| V. Simplicity and Honesty | No new provider; no degraded keyword-only mode; README states the speed/quality trade-off; every failure has a one-line message naming the fix. | ✅ |
| Technical constraints | Provider-agnostic, configured not hard-coded (defaults overridable); no key needed for dev/tests (local server or `hash`); secrets from env. | ✅ |
| Workflow: ADR for project-wide decisions | ADR 0012 "Local-first models by default" amends ADR 0010's default. | ✅ planned |

**Gate result: PASS** (no violations; Complexity Tracking not needed).

**Post-design re-check**: the contracts cover FR-007..FR-013 (errors) and FR-001..FR-006
(defaults); provider-dependent defaults satisfy FR-005; R4's sizing leaves today's default
budget unchanged; no schema change. **PASS.**

## Project Structure

### Documentation (this feature)

```text
specs/014-local-first-models/
├── spec.md
├── plan.md              # this file
├── research.md          # R1–R9
├── data-model.md        # config fields and error types
├── quickstart.md        # automated + manual validation
├── contracts/
│   ├── configuration.md # defaults, OLLAMA_BASE_URL, validation
│   └── errors-api.md    # status codes and messages
├── checklists/requirements.md
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
src/openrag/
├── core/config.py                 # new defaults, provider-dependent defaults, empty base_url,
│                                  # llm.context_tokens (+ validation), embeddings.timeout_seconds
├── embeddings/
│   ├── errors.py                  # new: EmbeddingUnavailable
│   └── openai_compat.py           # timeout from config; unreachable / 404 / timeout → EmbeddingUnavailable
├── indexing/factory.py            # pass timeout to the embedder
├── generation/
│   ├── errors.py                  # LLMModelMissing, LLMContextTruncated; unreachable → 503
│   ├── llm_openai.py              # messages naming base_url / model / timeout; usage check
│   └── answerer.py                # passage budget from llm.context_tokens
├── api/app.py                     # map new errors; EmbeddingUnavailable → 503 on search/sync/query
└── cli.py                         # one-line EmbeddingUnavailable message; `openrag models` (R7)

tests/
├── conftest.py                    # explicit hash/fake config helper; guard against port 11434
├── test_config.py                 # defaults, provider-dependent defaults, empty base_url, context_tokens validation
├── test_embeddings.py             # embedder errors via MockTransport
├── test_llm_adapters.py           # unreachable 503, model missing, timeout message, truncation check
├── test_answerer.py               # budget from context_tokens
├── test_api.py                    # status mapping for new errors; health while server down
└── test_pgvector.py, test_vector_and_hybrid.py   # explicit hash embeddings where defaults were relied on

openrag.yaml.example, .env.example, deploy/docker-compose.yml, Makefile (models, help)
README.md (Quick start, upgrade notes, What works today), docs/adr/0012-local-first-models.md,
docs/adr/README.md, docs/feature-breakdown.md
```

**Structure Decision**: single package, existing layout; one new module
(`embeddings/errors.py`). No new provider module (R1).

## Complexity Tracking

Not needed: no constitution violations.
