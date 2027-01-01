---
description: "Tasks for 014 local-first models"
---

# Tasks: Local-First Models

**Input**: Design documents from `specs/014-local-first-models/`

**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md), [data-model.md](./data-model.md), [contracts/](./contracts/), [quickstart.md](./quickstart.md)

**Tests**: MANDATORY (constitution, Principle III). Each story's tests are written first and must fail before its implementation. No test may need Ollama or network (FR-020).

**Organization**: by user story (spec.md priorities: US1 P1, US2 P1, US3 P2, US4 P2).

## Format: `[ID] [P?] [Story] Description`

---

## Phase 1: Setup

- [X] T001 Confirm the baseline on `main` passes in this branch: `make test lint typecheck` and `make test-integration`; note the counts in the PR description — baseline 2027-01-01: lint clean, 241 unit (58 skipped), 299 Postgres

---

## Phase 2: Foundational (blocking)

**Purpose**: make the test suite independent of model defaults before any default changes (FR-021, research R8).

- [X] T002 Add to tests/conftest.py a `local_config(**overrides)` helper (or fixture) that builds an `OpenRAGConfig` with `embeddings: {provider: hash}` explicitly, and an autouse fixture that fails any test making a real HTTP request to `localhost:11434` / `host.docker.internal:11434` (patch `httpx.AsyncClient.send` to reject those hosts unless a test supplies its own transport)
- [X] T003 [P] Make tests that rely on default embeddings explicit (`provider: hash`) in tests/test_api.py, tests/test_vector_and_hybrid.py, tests/test_config.py and tests/test_pgvector.py (every `OpenRAGConfig(` / `EmbeddingConfig(` without a provider); run the suite: still green on `main`'s defaults

**Checkpoint**: suite passes and no longer depends on the embedder/LLM defaults.

---

## Phase 3: User Story 1 - Cited answers with nothing leaving the machine (P1) 🎯 MVP

**Goal**: with no `llm`/`embeddings` sections, OpenRAG answers and embeds through Ollama on the host; Docker reaches it; explicit settings still win.

**Independent Test**: quickstart.md "the default local stack"; automated: config defaults and provider-dependent defaults resolve as in contracts/configuration.md.

### Tests for User Story 1 (write first) ⚠️

- [X] T004 [P] [US1] Config default tests in tests/test_config.py: empty config → `data-model.md` LLMConfig.provider `openai`, LLMConfig.model `llama3.1:8b`, LLMConfig.base_url `http://localhost:11434/v1`, LLMConfig.api_key_env `""`, LLMConfig.timeout_seconds 300; EmbeddingConfig.provider `openai`, EmbeddingConfig.model `nomic-embed-text`, EmbeddingConfig.dimensions 768, EmbeddingConfig.send_dimensions false, EmbeddingConfig.timeout_seconds 120 (contracts/configuration.md "What a missing section means")
- [X] T005 [P] [US1] Provider-dependent default tests in tests/test_config.py (FR-005, contracts/configuration.md table): `llm: {provider: anthropic}` → model `claude-sonnet-5-5`; `embeddings: {provider: hash}` → model `hash`, dimensions 256; explicit values always win; `base_url: ""` and an unset `${OLLAMA_BASE_URL}` both resolve to `http://localhost:11434/v1`; a set `OLLAMA_BASE_URL` is used for both `llm` and `embeddings` when the example file is loaded
- [X] T006 [P] [US1] Test in tests/test_config.py that `openrag.yaml.example` loads and resolves to the same effective defaults as an empty config (FR-003), with `OLLAMA_BASE_URL` unset and set
- [X] T007 [P] [US1] Embedder test in tests/test_embeddings.py: with default config the request goes to `{base_url}/embeddings` without a `dimensions` field and without an `Authorization` header (MockTransport), and uses `data-model.md` EmbeddingConfig.timeout_seconds
- [X] T008 [P] [US1] End-to-end API test in tests/test_api.py with default `llm` settings and a MockTransport standing in for Ollama's `/v1/chat/completions` (and hash embeddings via `local_config`): sync then query returns a cited answer, the request went to `http://localhost:11434/v1`, no `Authorization` header (SC-002)

### Implementation for User Story 1

- [X] T009 [US1] In src/openrag/core/config.py implement the new defaults and provider-dependent defaults for `LLMConfig` and `EmbeddingConfig` per data-model.md (LLMConfig.provider, .model, .base_url, .api_key_env, .timeout_seconds; EmbeddingConfig.provider, .model, .dimensions, .base_url, .api_key_env, .send_dimensions, new EmbeddingConfig.timeout_seconds), with empty `base_url` meaning the local default (research R2, R3, R6)
- [X] T010 [US1] Pass `data-model.md` EmbeddingConfig.timeout_seconds through src/openrag/indexing/factory.py to `OpenAICompatibleEmbedder` in src/openrag/embeddings/openai_compat.py (replacing the hard-coded 60 s)
- [X] T011 [P] [US1] Rewrite the `llm` and `embeddings` sections of openrag.yaml.example local-first (`base_url: ${OLLAMA_BASE_URL}`, defaults written out, comment on `OLLAMA_CONTEXT_LENGTH`); document `OLLAMA_BASE_URL` (commented) in .env.example
- [X] T012 [P] [US1] In deploy/docker-compose.yml set `OLLAMA_BASE_URL: http://host.docker.internal:11434/v1` in the api service's `environment` and add `extra_hosts: ["host.docker.internal:host-gateway"]` (research R2)

**Checkpoint**: US1 tests pass; the default stack works per quickstart.

---

## Phase 4: User Story 2 - Clear guidance when the local model isn't ready (P1)

**Goal**: one-line errors naming the cause and fix for unreachable server, missing model, timeout and truncated prompt, on chat and embeddings; startup unaffected.

**Independent Test**: contracts/errors-api.md rows, each reproduced with MockTransport; quickstart "first-run errors".

### Tests for User Story 2 (write first) ⚠️

- [X] T013 [P] [US2] Adapter tests in tests/test_llm_adapters.py (MockTransport): connection refused → `LLMUnavailable` with status 503 and the message naming `base_url` and "Is Ollama"; Ollama 404 body `model "llama3.1:8b" not found, try pulling it first` and OpenAI `model_not_found` body → `LLMModelMissing` naming the model and `ollama pull llama3.1:8b`; timeout → `LLMTimeout` naming `llm.timeout_seconds`; messages contain no prompt text
- [X] T014 [P] [US2] Truncation tests in tests/test_llm_adapters.py (research R4): a reply whose `usage.prompt_tokens` is below 60% of the estimate (estimate > 1,024) raises `LLMContextTruncated` naming `OLLAMA_CONTEXT_LENGTH` and `llm.context_tokens`, and the text is not returned; replies without `usage`, with plausible counts, or with small prompts (≤ 1,024 estimated) pass; the 2026-12-31 sizes (≈1,300 tokens reported for ≈5,500 bytes) pass
- [X] T015 [P] [US2] Embedder error tests in tests/test_embeddings.py: unreachable, timeout and Ollama/OpenAI 404 model-missing → `EmbeddingUnavailable` with the messages in contracts/errors-api.md
- [X] T016 [P] [US2] Config validation test in tests/test_config.py: `data-model.md` LLMConfig.context_tokens defaults to 16384 and a value not greater than LLMConfig.max_tokens plus the allowance is rejected at load with both settings named
- [X] T017 [P] [US2] Answerer budget tests in tests/test_answerer.py: with defaults the passage budget is unchanged (`max_context_chars` 24,000 binds); with a small `context_tokens` the budget shrinks to `(context_tokens − max_tokens − allowance) × 3` characters and fewer passages are sent
- [X] T018 [P] [US2] Permission test in tests/test_answerer.py (Principle I): with a small `context_tokens` that trims passages, the prompt still contains only the caller's retrieved passages and never restricted text from another source
- [X] T019 [P] [US2] API mapping tests in tests/test_api.py: `LLMModelMissing` → 503, unreachable → 503, `LLMContextTruncated` → 502, `LLMTimeout` → 504; `EmbeddingUnavailable` during sync, search and query → 503 with the message; after a failed sync the source's cursor is unchanged; `GET /v1/health` is 200 and the app starts with nothing listening on 11434 (FR-010)
- [X] T020 [P] [US2] CLI test in tests/test_cli.py: an `EmbeddingUnavailable` during a CLI command that embeds prints one line (no traceback) and exits non-zero — **N/A**: no CLI command uses the configured embedder (`openrag search --path` always uses hash embeddings), so there is nothing to print or test

### Implementation for User Story 2

- [X] T021 [US2] Add `LLMModelMissing` and `LLMContextTruncated` to src/openrag/generation/errors.py; make unreachable `LLMUnavailable` carry status 503 (research R5)
- [X] T022 [US2] In src/openrag/generation/llm_openai.py: messages naming `base_url` for unreachable, 404-model-missing detection (Ollama and OpenAI bodies), timeout message naming `llm.timeout_seconds`, and the `usage.prompt_tokens` truncation check (research R4)
- [X] T023 [US2] Add `context_tokens` to `LLMConfig` with load-time validation in src/openrag/core/config.py (`data-model.md` LLMConfig.context_tokens)
- [X] T024 [US2] Compute the passage budget from `data-model.md` LLMConfig.context_tokens and LLMConfig.max_tokens in src/openrag/generation/answerer.py (research R4); pass the LLM config from src/openrag/api/app.py where the `Answerer` is built
- [X] T025 [US2] Create src/openrag/embeddings/errors.py with `EmbeddingUnavailable`; raise it from src/openrag/embeddings/openai_compat.py for connection errors, timeouts and 404 model-missing; export it from src/openrag/embeddings/__init__.py
- [X] T026 [US2] In src/openrag/api/app.py map `LLMModelMissing`/`LLMContextTruncated` in `_status_for`, and catch `EmbeddingUnavailable` in sync, search and query handlers → 503 (contracts/errors-api.md)
- [X] T027 [US2] In src/openrag/cli.py print `EmbeddingUnavailable` as one line and exit non-zero — **N/A**: no CLI command uses the configured embedder (`openrag search --path` always uses hash embeddings), so there is nothing to print or test

**Checkpoint**: every row of contracts/errors-api.md is covered by a passing test.

---

## Phase 5: User Story 3 - Opt in to Claude with configuration only (P2)

**Goal**: Claude and hosted embeddings remain a config change; Docker needs no rebuild.

**Independent Test**: quickstart "opt in to Claude"; automated: anthropic config path unchanged.

### Tests for User Story 3 (write first) ⚠️

- [X] T028 [P] [US3] Tests in tests/test_llm_adapters.py and tests/test_config.py: `llm: {provider: anthropic}` builds `AnthropicLLM` with model `claude-sonnet-5-5`, and spec 003's missing-extra / missing-key errors are unchanged (existing tests re-run with the provider now explicit)
- [X] T029 [P] [US3] Test in tests/test_config.py that the commented Claude and hosted-embedding blocks in openrag.yaml.example, when uncommented, load and resolve to the expected providers (parse the example with the comment markers removed)

### Implementation for User Story 3

- [X] T030 [US3] Add the commented opt-in blocks to openrag.yaml.example: Claude (`provider: anthropic`, model, effort, `ANTHROPIC_API_KEY`) and hosted embeddings (`base_url: https://api.openai.com/v1`, `api_key_env: OPENAI_API_KEY`, model, dimensions, `send_dimensions: true`) with the "new table + re-sync" note (FR-016)
- [X] T031 [US3] Verify deploy/Dockerfile still installs `.[postgres,anthropic]` (FR-015); add a comment there explaining why the extra stays

**Checkpoint**: switching to Claude is config-only, locally and in Docker.

---

## Phase 6: User Story 4 - First-time setup and upgrade (P2)

**Goal**: a new user reaches a cited answer from the README alone; existing users can upgrade.

**Independent Test**: quickstart end to end on a clean machine with Ollama installed; upgrade path from a hash table.

### Tests for User Story 4 (write first) ⚠️

- [X] T032 [P] [US4] Test in tests/test_config.py (or a small tests/test_makefile.py) that the models `make models` would pull are read from the loaded config with fallback to the defaults (test the helper the target calls, e.g. `openrag models` CLI subcommand printing the two model names), without running Ollama
- [X] T033 [P] [US4] Test in tests/test_pgvector.py (real pgvector) that a table created with `hash`/256 is refused at startup under the new default embeddings with the #22 message naming drop + re-sync

### Implementation for User Story 4

- [X] T034 [US4] Add an `openrag models` CLI subcommand in src/openrag/cli.py that prints the configured chat and embedding model names (used by the Makefile)
- [X] T035 [US4] Add `models` and `help` targets to Makefile (research R7): pull the configured models when `ollama` (or `$OLLAMA_BIN`) is available, print how to start Ollama with `OLLAMA_CONTEXT_LENGTH=16384`, otherwise print per-platform install instructions (no Homebrew/admin needed)
- [X] T036 [US4] Rewrite README.md Quick start local-first (install Ollama, `make models`, start with `OLLAMA_CONTEXT_LENGTH`, `make up`, ask), state the speed/quality trade-off and timeouts for CPU vs GPU, show the Claude opt-in, add upgrade notes (old hash tables: drop or new table, re-sync; hosted OpenAI users must now write `base_url`/`api_key_env`), the Linux `OLLAMA_HOST` note, the truncation-check limit, and update "What works today" and the providers table near line 367
- [X] T037 [P] [US4] Write docs/adr/0012-local-first-models.md (research R9) and add it to docs/adr/README.md; note in docs/adr/0010-answer-generation.md that 0012 amends its default provider
- [X] T038 [P] [US4] Update docs/feature-breakdown.md for #32

**Checkpoint**: README alone gets a new user to a cited answer.

---

## Phase 7: Polish & cross-cutting

- [X] T039 Run `make test lint typecheck` and `make test-integration` three times in a row; confirm no leftover tables and that the port-11434 guard never fired
- [ ] T040 Manual validation per quickstart.md on a machine with Ollama (default stack, first-run errors, Claude opt-in, upgrade); record timings and results in the PR description — **open**: needs the user's Ollama (and `nomic-embed-text` pulled); not run by the agent
- [X] T041 Update specs/003-answer-generation/contracts/query-api.md to point at contracts/errors-api.md for the changed 502→503 row

---

## Dependencies & Execution Order

- Phase 1 → Phase 2 (blocks everything) → US1 → US2 (US2's config/answerer tasks build on US1's config changes) → US3 and US4 (independent of each other) → Polish.
- Within a story: tests first (must fail), then implementation.
- Same-file sequencing: tests/test_config.py tasks (T004–T006, T016, T028–T029, T032) are listed [P] across stories but edit one file — run them in order within a session; src/openrag/core/config.py: T009 before T023; src/openrag/api/app.py: T024 before T026; src/openrag/cli.py: T027 before T034; openrag.yaml.example: T011 before T030.

## Parallel Examples

- US1 tests: T007 (test_embeddings.py) ∥ T008 (test_api.py) ∥ T004–T006 (test_config.py, one session).
- US1 implementation: T011 (example/.env) ∥ T012 (compose) ∥ T009→T010.
- US2 tests: T013–T014 (test_llm_adapters.py) ∥ T015 (test_embeddings.py) ∥ T017–T018 (test_answerer.py) ∥ T019 (test_api.py) ∥ T020 (test_cli.py).
- US4: T037 ∥ T038 ∥ T034→T035; T036 last (it documents the others).

## Implementation Strategy

- **MVP**: Phases 1–3 (US1) give the local default; ship only together with US2, since a local default without clear first-run errors would feel broken (both P1).
- Then US3 (small) and US4 (docs/setup), then Polish.
- One PR for the feature (`Closes #32`), ADR 0012 included (constitution workflow step 3).
