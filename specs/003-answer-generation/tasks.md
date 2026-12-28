---

description: "Task list for 003-answer-generation (issue #3)"
---

# Tasks: Answer Generation with Citations

**Input**: Design documents from `specs/003-answer-generation/`

**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md), [data-model.md](./data-model.md), [contracts/query-api.md](./contracts/query-api.md), [quickstart.md](./quickstart.md)

**Tests**: MANDATORY (constitution, Principle III). Each story's tests are written first
and must FAIL before its implementation. Answer-flow tests use a fake LLM (no key, no
network); the store is exercised against real pgvector in the end-to-end test.

**Organization**: grouped by user story so each can be implemented and tested on its own.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1–US5 from [spec.md](./spec.md)

## Path Conventions

Single Python package: `src/openrag/`, tests in `tests/` (see plan.md, Project Structure).

---

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` and `make test-integration` on `003-answer-generation` (Makefile) and record a green baseline
- [X] T002 Add the optional extra `anthropic = ["anthropic>=2.25,<3"]` in pyproject.toml and include it in the `dev` extra so `make install` and CI (`pip install -e ".[dev]"`) get it; install it into the local virtualenv and confirm `import anthropic` and that `AsyncAnthropic().beta.messages.create` exists in the installed version (research R2)

---

## Phase 2: Foundational (blocking prerequisites)

**Purpose**: configuration, error types, chunk metadata for citations, and the test fake.

- [X] T003 [P] Write failing tests in tests/test_config.py for the new settings: `data-model.md` `ModelConfig` defaults (`max_tokens` 4096, `timeout_seconds` 30, `max_retries` 1, `effort` `medium`, `fallbacks` true, `base_url`, `api_key_env` `OPENAI_API_KEY`), `effort` limited to `low|medium|high|xhigh|max`, `provider` limited to `anthropic|openai`; `GenerationConfig` defaults (`max_passages` 8, `max_context_chars` 24000) and minimums; `openrag.yaml.example` still parses
- [X] T004 [P] Write failing tests in tests/test_chunking.py: chunks carry `data-model.md` `Chunk.metadata` keys `title`, `url`, `source`, `source_name` from their document, alongside the existing `breadcrumb`
- [X] T005 Implement T003 in src/openrag/core/config.py (as `LLMConfig(ModelConfig)` for `llm:`, so `EmbeddingConfig`, which also extends `ModelConfig`, is unaffected): the new `ModelConfig` fields per `data-model.md` `ModelConfig` (`provider`, `model`, `max_tokens`, `timeout_seconds`, `max_retries`, `effort`, `fallbacks`, `temperature`, `base_url`, `api_key_env`) and `GenerationConfig` (`max_passages`, `max_context_chars`) as `OpenRAGConfig.generation`
- [X] T006 [P] Implement T004 in src/openrag/chunking/text.py: add the four metadata keys (`data-model.md` `Chunk.metadata`)
- [X] T007 [P] Create src/openrag/generation/errors.py with `LLMNotConfigured`, `LLMTimeout`, `LLMUnavailable`, `LLMRefused` (each carrying a user-facing message), and add `FakeLLM` to tests/conftest.py: scripted replies (or a raised error), records every `(system, prompt)` it receives

**Checkpoint**: settings, error types, citation metadata and the fake exist.

---

## Phase 3: User Story 1 - Ask a question, get a cited answer (Priority: P1) 🎯 MVP

**Goal**: `/v1/query` returns an answer with `[n]` markers and matching citations.

**Independent Test**: index the retry-policy document, ask about it with a fake model
that cites `[1]`; the answer and citations match (spec US1).

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T008 [P] [US1] Unit tests in tests/test_prompt_citations.py: passages grouped by document and numbered 1..k in ranking order; each document block lists its passages in order with its title; the user message wraps documents in `<documents>` and ends with the question; markers `[2]`, `[1, 3]` and `[1][3]` are parsed; numbers outside 1..k are removed from the text; cited documents are renumbered 1..m by first appearance; one `Citation` per cited document with `document_id`, `title`, `source`, `url` (research R4; `data-model.md` Citation)
- [X] T009 [P] [US1] Unit tests in tests/test_answerer.py with in-memory stores and `FakeLLM`: a question about an indexed document returns the fake's answer with citations pointing to it; two documents cited get numbers 1 and 2; `latency_ms` ≥ 0; at most `max_passages` passages and at most `max_context_chars` characters reach the prompt, most relevant first (FR-009); passages from chunks indexed without the new metadata still produce a citation (title from breadcrumb, source type from config, no url; research R7)
- [X] T010 [P] [US1] API test in tests/test_api.py: `POST /v1/query` with a `FakeLLM` returns 200 and the body shape in contracts/query-api.md (answer, citations, latency_ms); empty question and a 2,001-character question → 422

### Implementation for User Story 1

- [X] T011 [US1] Implement src/openrag/generation/prompt.py (`SYSTEM_PROMPT` with the answer-only-from-documents, cite-with-[n], `NO_ANSWER` and treat-documents-as-material rules; document grouping/numbering; user message) and src/openrag/generation/citations.py (marker parsing, removal, renumbering, `Citation` building per `data-model.md` `Citation.id`, `Citation.document_id`, `Citation.title`, `Citation.source`, `Citation.url`). T008 passes
- [X] T012 [US1] Implement src/openrag/generation/answerer.py: `Answerer(retriever, llm, sources_by_name, generation_config)` with `answer(question, principal, sources)`: retrieve as the caller, select passages within `data-model.md` `GenerationConfig.max_passages` and `GenerationConfig.max_context_chars`, build prompt, call `llm.complete`, build `Answer` per `data-model.md` `Answer.answer`, `Answer.citations`, `Answer.latency_ms`. T009 passes
- [X] T013 [US1] Wire `/v1/query` in src/openrag/api/app.py: tighten `QueryRequest` per `data-model.md` `QueryRequest.question` (1–2,000 chars); build the `Answerer` at startup with an injectable LLM (`create_app(config, llm=...)` for tests); return `Answer`. T010 passes; run `make lint typecheck test`

**Checkpoint**: cited answers work end to end with any `LLM`.

---

## Phase 4: User Story 2 - Never answer from content the user can't see (Priority: P1)

**Goal**: nothing the caller can't see reaches the model, the answer or the citations;
the sources filter limits what is used.

**Independent Test**: restricted source; same question as member and outsider; the
outsider's captured prompt, answer and citations contain nothing from it (spec US2).

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [X] T014 [P] [US2] Unit tests in tests/test_answerer.py: with a source restricted to `payments` and a public one, the `FakeLLM`-recorded prompt for an outsider contains none of the restricted text or document ids, and neither do the answer or citations, even when the fake tries to cite a number for it; a member's prompt includes it (FR-002, FR-003, SC-002)
- [X] T015 [P] [US2] Unit tests in tests/test_answerer.py and tests/test_api.py for the sources filter: only passages from requested sources reach the prompt (via chunk `source_name`, falling back to the document id prefix); an unknown source name → 400 naming it (`data-model.md` `QueryRequest.sources`; FR-004)
- [X] T016 [P] [US2] Integration test in tests/test_pgvector.py: `create_app` on real pgvector with a restricted and a public source, `FakeLLM`; after syncing, `/v1/query` as an outsider never puts restricted text in the recorded prompt, answer or citations, and as a member cites the restricted document (FR-015)

### Implementation for User Story 2

- [X] T017 [US2] In src/openrag/generation/answerer.py and src/openrag/api/app.py: validate `data-model.md` `QueryRequest.sources` against configured names (400) and filter retrieved candidates by source before selecting passages (research R6); confirm the prompt is built only from the retriever's results. T014–T016 pass; run `make lint typecheck test` and `make test-integration`

**Checkpoint**: permission and source guarantees hold.

---

## Phase 5: User Story 3 - "I don't know" instead of a made-up answer (Priority: P1)

**Goal**: no retrieved passages → standard no-answer message without calling the model;
`NO_ANSWER` from the model → same message, no citations.

**Independent Test**: a question with no relevant content gets the no-answer message and
no citations; the fake records no call (spec US3).

### Tests for User Story 3 (MANDATORY - write first) ⚠️

- [X] T018 [P] [US3] Unit tests in tests/test_answerer.py and tests/test_prompt_citations.py: no retrieved passages (empty index, or nothing the caller may see) → the standard message from contracts/query-api.md, `citations == []`, and `FakeLLM` recorded no call (FR-007); a model reply of `NO_ANSWER` (also with surrounding whitespace or punctuation) → the same message, no citations; the system prompt contains the `NO_ANSWER` and treat-documents-as-material instructions (FR-008)

### Implementation for User Story 3

- [X] T019 [US3] In src/openrag/generation/answerer.py and src/openrag/generation/citations.py: short-circuit when no passages are selected, and map a `NO_ANSWER` reply to the standard message. T018 passes; run `make lint typecheck test`

**Checkpoint**: no invented answers.

---

## Phase 6: User Story 4 - Choose the model provider; develop without one (Priority: P2)

**Goal**: Anthropic and OpenAI-compatible adapters chosen by config; clear errors; no key
needed to start, search, sync or test.

**Independent Test**: test suite passes with no keys; configured provider answers;
missing key → 503 on `/v1/query` while search works (spec US4).

### Tests for User Story 4 (MANDATORY - write first) ⚠️

- [X] T020 [P] [US4] Adapter tests in tests/test_llm_adapters.py for `AnthropicLLM` with the SDK call patched: sends `model`, `max_tokens`, `system`, the user message, `output_config.effort`, and (with `fallbacks` on) `betas=["server-side-fallback-2026-07-01"]` + `fallbacks="default"`; never sends `temperature` or `thinking`; returns only text blocks joined; `stop_reason == "refusal"` → `LLMRefused`; SDK `AuthenticationError` → `LLMNotConfigured`, `RateLimitError`/`APIStatusError`/`APIConnectionError` → `LLMUnavailable`, `APITimeoutError` → `LLMTimeout`; no credentials at client creation → `LLMNotConfigured` naming `ANTHROPIC_API_KEY`; client built lazily (constructing the adapter contacts nothing) (research R2; `data-model.md` `ModelConfig.effort`, `ModelConfig.fallbacks`, `ModelConfig.timeout_seconds`, `ModelConfig.max_retries`)
- [X] T021 [P] [US4] Adapter tests in tests/test_llm_adapters.py for `OpenAICompatibleLLM` with `httpx.MockTransport`: posts to `{base_url}/chat/completions` with system+user messages, `temperature`, `max_tokens`; bearer header only when the key env var is set and non-empty; 401/403 → `LLMNotConfigured`; timeout → `LLMTimeout`; other HTTP/connection errors → `LLMUnavailable`; `build_llm` returns the adapter matching `llm.provider` (research R3)
- [X] T022 [P] [US4] API tests in tests/test_api.py: with a `FakeLLM` raising each error, `/v1/query` returns 503 (`LLMNotConfigured`, detail names the setting), 502/503 (`LLMUnavailable`), 504 (`LLMTimeout`), 422 (`LLMRefused`), never a partial answer; an app with the default Anthropic config and no credentials starts, serves `/v1/health`, `/v1/search` and sync, and `/v1/query` returns 503 (FR-012, FR-014; contracts/query-api.md Errors)

### Implementation for User Story 4

- [X] T023 [US4] Implement src/openrag/generation/llm_anthropic.py (`AnthropicLLM` per research R2, using `data-model.md` `ModelConfig.model`, `ModelConfig.max_tokens`, `ModelConfig.effort`, `ModelConfig.fallbacks`, `ModelConfig.timeout_seconds`, `ModelConfig.max_retries`), src/openrag/generation/llm_openai.py (`OpenAICompatibleLLM` per research R3, using `ModelConfig.base_url`, `ModelConfig.api_key_env`, `ModelConfig.temperature`), and src/openrag/generation/factory.py (`build_llm`, keyed by `ModelConfig.provider`). T020–T021 pass
- [X] T024 [US4] In src/openrag/api/app.py: build the LLM with `build_llm(config.llm)` at startup unless one is injected, close it on shutdown, and map generation errors to the statuses in contracts/query-api.md. T022 passes; run `make lint typecheck test`

**Checkpoint**: real providers selectable; keyless operation is safe.

---

## Phase 7: User Story 5 - Clear answer when streaming is requested (Priority: P3)

### Tests for User Story 5 (MANDATORY - write first) ⚠️

- [X] T025 [P] [US5] API test in tests/test_api.py: `stream: true` → 400 whose detail says streaming isn't supported yet and mentions #30, and the LLM is not called; `stream` omitted → 200 (`data-model.md` `QueryRequest.stream`; FR-013)

### Implementation for User Story 5

- [X] T026 [US5] In src/openrag/api/app.py reject `data-model.md` `QueryRequest.stream` = `true` before retrieval with the 400 from contracts/query-api.md. T025 passes

**Checkpoint**: all five stories work independently.

---

## Phase 8: Polish & Cross-Cutting Concerns

- [X] T027 [P] Write docs/adr/0010-answer-generation.md (Accepted on merge): grounded prompt and citation contract, only the caller's retrieved passages reach the model, provider adapters (Anthropic with fallbacks and no temperature; OpenAI-compatible), keyless dev/test, streaming deferred; add it to docs/adr/README.md (research R11)
- [X] T028 [P] Configuration and packaging: `llm` and `generation` settings with comments in openrag.yaml.example; key comments in .env.example; deploy/Dockerfile installs `.[postgres,anthropic]`
- [X] T029 [P] README.md: `/v1/query` usage with a real example response, setup (credentials, extra, local OpenAI-compatible models), the error table, the no-answer behaviour; remove "supports streaming" and point to #30; move answer generation out of "planned" in the status table; upgrade note (re-sync for citation titles and links). docs/feature-breakdown.md: F1.5 ✅ (#3), summary and suggested order updated
- [X] T030 Run specs/003-answer-generation/quickstart.md: steps 1 and 3 always (keyless 503 with search working, stream 400, no-answer, restricted source); step 2 only if credentials are available; record what was and wasn't run. **Run 2026-12-28:** step 3 passed on a local API + pgvector (503 naming ANTHROPIC_API_KEY with health/sync/search working; stream 400 citing #30; unknown source 400; outsider on a restricted-only source got the no-answer message without a model call; member reached the model step). Step 2 not run: no Anthropic credentials on this machine. Real-model answer quality (SC-001) and latency (SC-006) remain manual checks (analysis C1, E3)
- [X] T031 Final gate: `make lint typecheck`, `make test`, `make test-integration` three times in a row; open the PR with `Closes #3`, request reviews from `abhinickz` and `tushar-karanje`, and move the board card to **In review**

---

## Dependencies & Execution Order

- **Setup (T001–T002)** → **Foundational (T003–T007)** → US1 → (US2, US3, US4, US5) → Polish.
- **US1** needs Phase 2. **US2** and **US3** build on US1's `answerer.py`. **US4**
  needs Phase 2 (errors) and US1's app wiring. **US5** needs US1's endpoint.
- Several stories edit src/openrag/generation/answerer.py and src/openrag/api/app.py:
  apply their implementation tasks in order (T012 → T017 → T019; T013 → T017 → T024 → T026).
- T031 last before the PR.

### Parallel Opportunities

- T003/T004 tests; T006/T007; T008–T010; T014–T016; T020–T022; T027–T029.

## Parallel Example: User Story 1

```bash
Task: "T008 prompt and citation unit tests in tests/test_prompt_citations.py"
Task: "T009 answerer flow tests in tests/test_answerer.py"
Task: "T010 /v1/query API test in tests/test_api.py"
```

## Implementation Strategy

1. MVP: Phases 1–3 (US1) → cited answers with any `LLM` implementation.
2. US2 + US3 → the trust guarantees (permissions, no invented answers): required before release.
3. US4 → real providers and keyless safety. US5 → honest streaming flag.
4. Polish → ADR, config, README; one PR `Closes #3`, needing one approving review (main is protected).

## Notes

- [P] = different files, no unfinished dependencies.
- Commit after each phase, staging files by explicit path.
- No test may contact a real model provider.
