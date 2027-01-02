# Feature Specification: Local-First Models

**Feature Branch**: `014-local-first-models`

**Created**: 2026-12-31

**Status**: Draft

**Input**: User description: "Issue #32 — Local-first models: Ollama as the default LLM and embedder, Claude optional. Make a fully local stack the default: no API key, no data leaving the machine. Claude stays available as an opt-in. Owner decisions (2026-12-29): delivered as a follow-up spec after PR #31; Ollama runs natively on the host (the API container reaches it at http://host.docker.internal:11434/v1, outside Docker http://localhost:11434/v1); embeddings move to Ollama too (nomic-embed-text, 768 dimensions), replacing the hash embedder as the default, hash stays for tests/offline, existing tables must be dropped and re-synced; default chat model llama3.1:8b (configurable). Scope: defaults in code, openrag.yaml.example and Docker Compose agree; Claude optional via llm.provider: anthropic and the anthropic extra; clear local errors for 'Ollama not reachable' and 'model not pulled' for chat and embeddings, startup never needs a model; make help for first-time setup; README Quick start local-first with upgrade notes; an ADR updating ADR 0010's default; no test needs Ollama. Findings from the real-model run of PR #31 (2026-12-31): a CPU-only Intel Mac took 40–80 s per answer with llama3.1:8b, so the 30 s default llm.timeout_seconds is too short for local CPU models; Ollama's default context window (4k tokens) silently truncates prompts unless OLLAMA_CONTEXT_LENGTH is raised (16384 was used); the 8B model paraphrased one answer half-wrong. Short name: local-first-models."

**Tracking**: [#32](https://github.com/iimranahmed/OpenRAG/issues/32) · follows [#3](https://github.com/iimranahmed/OpenRAG/issues/3) / [spec 003](../003-answer-generation/spec.md) · updates [ADR 0010](../../docs/adr/0010-answer-generation.md)

## Clarifications

### Session 2026-12-31

- Q: How should OpenRAG prevent silent prompt truncation by the local server? → A: Add
  `llm.context_tokens` (default 16384); size passages so the prompt fits; after each
  reply compare the server-reported prompt tokens with what was sent and return a clear
  error telling the user to raise `OLLAMA_CONTEXT_LENGTH` when the server counted fewer;
  the docs and setup target set that variable.
- Q: What should the default `llm.timeout_seconds` be? → A: 300 s, with the docs
  suggesting a lower value on GPU machines.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Cited answers with nothing leaving the machine (Priority: P1)

A developer or small team installs OpenRAG and Ollama, pulls the two default models,
copies the example configuration unchanged, syncs a folder and asks a question. They get
a cited answer without creating any account, setting any API key, or sending any
document text, question or answer to a third party.

**Why this priority**: This is the point of the issue: today the default answer path
needs a Claude API key and sends passages to a hosted service, which rules OpenRAG out
for private or air-gapped content and adds a cost before anyone has tried it.

**Independent Test**: On a machine with Ollama running and both default models pulled,
start OpenRAG with the example configuration and no API keys set, sync the example
source and ask a question it covers; the reply cites a document, and a network capture
shows no traffic to any host other than the local machine.

**Acceptance Scenarios**:

1. **Given** Ollama is running locally with the default chat and embedding models pulled,
   and the example configuration is used as-is, **When** the user syncs `local-docs` and
   asks a question the docs answer, **Then** the response contains an answer with at
   least one citation to a `local-docs` document, and no API key was required.
2. **Given** the same setup, **When** the user searches, syncs or asks questions,
   **Then** no request leaves the machine (every model call goes to the configured local
   address).
3. **Given** OpenRAG runs in Docker (`make up`) and Ollama runs natively on the host,
   **When** the user asks a question, **Then** the API container reaches Ollama on the
   host without extra configuration and answers as in scenario 1.
4. **Given** a configuration file written before this feature that names its providers
   explicitly (for example the previous example file with `embeddings.provider: hash`
   and `llm.provider: anthropic`), **When** OpenRAG starts, **Then** it behaves exactly as
   before: explicit settings always win over the new defaults.

---

### User Story 2 - Clear guidance when the local model isn't ready (Priority: P1)

A first-time user forgets to start Ollama, or hasn't pulled a model yet. Instead of a
stack trace or a vague "provider failed", OpenRAG tells them exactly what is wrong and
the one command that fixes it, for both answering and indexing.

**Why this priority**: With hosted models the failure modes were "no key" and "provider
busy". Local models add new, very common first-run failures (server not running, model
not downloaded, model too slow for the timeout, prompt larger than the model's window).
Without clear messages the local-first default would feel broken on day one.

**Independent Test**: With no Ollama server listening, ask a question and sync a source;
then with Ollama running but the chat model not pulled, ask again. Each response names
the address tried or the missing model and the fix.

**Acceptance Scenarios**:

1. **Given** nothing is listening at the configured model address, **When** the user
   asks a question, **Then** the response is a "service unavailable" error that names
   the address and asks whether Ollama is running.
2. **Given** nothing is listening at the configured embedding address, **When** the user
   syncs a source or searches, **Then** the operation fails with an error that names the
   address and asks whether Ollama is running, and the source's sync position does not
   advance, so the next sync retries the same documents.
3. **Given** Ollama is running but the configured chat model has not been pulled,
   **When** the user asks a question, **Then** the error names the model and gives the
   exact pull command (for example "run `ollama pull llama3.1:8b`").
4. **Given** Ollama is running but the configured embedding model has not been pulled,
   **When** the user syncs or searches, **Then** the error names the model and gives the
   exact pull command.
5. **Given** Ollama is not running, **When** OpenRAG starts, **Then** it starts normally
   (startup never contacts a model), and the health check reports the API as up.
6. **Given** the model takes longer than the configured timeout to answer, **When** the
   user asks a question, **Then** the error says the model did not answer in time and
   names the setting to raise.
7. **Given** a question whose prompt would exceed the model's context window, **When**
   the user asks it, **Then** OpenRAG never lets the model silently answer from a cut-off
   prompt: the passages sent are sized to fit the configured context window, and if the server
   reports processing clearly fewer prompt tokens than were sent, the user gets a clear error
   telling them to raise the server's context window (for Ollama,
   `OLLAMA_CONTEXT_LENGTH`) instead of an answer.

---

### User Story 3 - Opt in to Claude (or another hosted model) with configuration only (Priority: P2)

A team that prefers answer quality or speed over locality switches answering to Claude
by changing the `llm` section and providing a key. In Docker no rebuild is needed.

**Why this priority**: Claude remains a supported, first-class option (ADR 0010); the
change is only which option is the default.

**Independent Test**: Set `llm.provider: anthropic` with a model and an API key, restart,
and ask a question; the answer comes from Claude, with the same citation behaviour.

**Acceptance Scenarios**:

1. **Given** `llm.provider: anthropic` and a valid key, **When** the user asks a question,
   **Then** Claude answers, exactly as specified in spec 003.
2. **Given** the Docker image built by `make up`, **When** the user switches `llm` to
   Anthropic and restarts the container, **Then** it works without rebuilding the image.
3. **Given** a local (non-Docker) install without the Anthropic extra, **When** the user
   selects `provider: anthropic`, **Then** questions fail with the existing clear error
   naming the extra to install (spec 003), and everything else keeps working.
4. **Given** the user switches embeddings to a hosted provider, **When** they sync,
   **Then** the existing embedding-model check (#22) tells them the index was built with
   another model and must be re-synced into a new or dropped table.

---

### User Story 4 - First-time setup and upgrade in a few commands (Priority: P2)

A new user follows the README Quick start: install Ollama, pull the models, start
OpenRAG, ask a question. An existing user upgrading from the hash/Claude defaults finds
upgrade notes telling them what changes and how to re-sync.

**Why this priority**: The default is only useful if getting to it is easy; existing
installs must not break silently.

**Independent Test**: Follow the README Quick start on a clean machine that has Ollama
installed; reach a cited answer using only the documented commands. Follow the upgrade
notes on an install with a hash-embedded table; reach a working re-synced index.

**Acceptance Scenarios**:

1. **Given** a clean checkout, **When** the user runs the documented setup help (`make`
   target), **Then** it says how to install Ollama for their platform, pulls the default
   chat and embedding models if Ollama is present, and explains how to raise the
   context window and timeout for CPU-only machines.
2. **Given** an index built with the previous default (hash, 256 dimensions), **When**
   the user switches to the new embedding default, **Then** startup refuses with the
   existing clear "built with another embedding model" message and the upgrade notes
   explain dropping the table (or choosing a new one) and re-syncing.
3. **Given** the README, **When** a user reads the Quick start, **Then** it leads with
   the local stack, states the hardware trade-off (local 8B models are slower and less
   accurate than hosted models; CPU-only machines take around a minute per answer), and
   shows how to opt in to Claude.

---

### Edge Cases

- **Docker on Linux**: the host address name used by Docker Desktop is not defined by
  default on Linux; the compose setup must make the host reachable from the container
  there too, or the docs must say how.
- **Ollama on another machine or port**: the address is configurable for chat and
  embeddings independently, including through an environment variable so the same
  configuration file works inside and outside Docker.
- **Ollama listening only on 127.0.0.1**: when the container cannot reach it, the error
  names the address tried; the docs say how to make Ollama listen on the address Docker
  uses.
- **Slow first request**: the first request after Ollama starts loads the model into
  memory and can take much longer than later ones; the default timeout must allow it.
- **Embedding model returns a different size** than configured: the existing dimension
  check fails the sync with a clear message (unchanged).
- **Embedding model that rejects a requested size**: the default configuration must not
  send options the local embedding endpoint rejects.
- **Large sync on a slow machine**: embedding batches must not time out under the
  default settings on a CPU-only machine for documents of ordinary size.
- **Ollama stops mid-sync**: the sync fails with the "is Ollama running?" message and
  the sync position does not advance, so the next sync retries. Documents written before
  the failure stay indexed. As today, the one document being written when the failure
  happens can be missing from search until the next successful sync, because its old
  chunks are replaced before the new ones are embedded (existing pipeline behaviour, not
  changed here).
- **Model answers `NO_ANSWER` or wraps it in prose**: handled by spec 003's rules
  (unchanged).
- **Explicit hash embeddings**: still supported for tests and offline use; selecting it
  needs no model server.
- **Search with the default embedder while Ollama is down**: search fails with the same
  clear message rather than silently returning keyword-only results (no hidden degraded
  mode).

## Requirements *(mandatory)*

### Functional Requirements

**Defaults**

- **FR-001**: With no `llm` section, OpenRAG MUST answer with a local OpenAI-compatible
  model server: model `llama3.1:8b`, address `http://localhost:11434/v1`, no API key.
- **FR-002**: With no `embeddings` section, OpenRAG MUST embed with the local model
  server: model `nomic-embed-text`, 768 dimensions, same default address, no API key.
- **FR-003**: The code defaults, `openrag.yaml.example` and the Docker Compose setup
  MUST agree on these defaults. In Docker, the model address MUST point at the host
  (`http://host.docker.internal:11434/v1`) without the user editing the configuration
  file, while the same file outside Docker uses `localhost`.
- **FR-004**: The model addresses for chat and embeddings MUST each be overridable by an
  environment variable referenced from the example configuration, so one file serves
  Docker and non-Docker runs.
- **FR-005**: Settings written explicitly in a configuration file MUST always take
  precedence over the new defaults; configurations that name hash embeddings or the
  Anthropic provider keep working unchanged. A configuration that names
  `provider: openai` (chat or embeddings) but relies on the old default address
  (`https://api.openai.com/v1`) and key variable now points at the local server; it fails
  with the "is Ollama running?" error, never sends data elsewhere, and the upgrade notes
  tell hosted-OpenAI users to write `base_url` and `api_key_env` explicitly.
- **FR-006**: The default answer timeout MUST be long enough for a local 8B model on a
  CPU-only machine, including the first request that loads the model: the default
  `llm.timeout_seconds` is 300, and the docs suggest a lower value on GPU machines. The embedding request timeout
  MUST likewise allow default-size batches on a CPU-only machine.

**Local-model errors**

- **FR-007**: When the configured model server cannot be reached, `/v1/query` MUST
  return 503 with a message naming the address and asking whether Ollama (or the
  configured server) is running.
- **FR-008**: When the configured chat model is not available on the server, `/v1/query`
  MUST return 503 naming the model and, for Ollama, the exact pull command.
- **FR-009**: When the embedding server cannot be reached or the embedding model is not
  available, sync and search MUST fail with a clear error (naming the address or the
  model and the pull command) and HTTP 503 (a dependency failure, not a server bug); a
  failed sync MUST NOT advance the source's sync position.
- **FR-010**: Startup MUST NOT contact any model server (Principle IV); `/v1/health`
  MUST report the API as up when the model server is down.
- **FR-011**: A timeout MUST name the setting to raise.
- **FR-012**: OpenRAG MUST NOT let a model answer from a prompt the server has silently
  truncated. A new `llm.context_tokens` setting (default 16384) states the model's
  context window; the passages sent MUST be sized so the whole prompt plus the answer
  budget fits it; and when the server reports clearly fewer prompt tokens than OpenRAG
  sent (beyond what a token estimate made without the model's tokenizer can explain),
  `/v1/query` MUST return an error (not the answer) naming the server setting to raise
  (for Ollama, `OLLAMA_CONTEXT_LENGTH`). The detection threshold and its limit (a small
  cut can go undetected) MUST be documented. The setup target and docs MUST set or explain
  `OLLAMA_CONTEXT_LENGTH` to match the default.
- **FR-013**: Error messages MUST NOT include document text, prompts or keys.

**Opting in to hosted models**

- **FR-014**: `llm.provider: anthropic` MUST keep working exactly as in spec 003
  (credentials checked on first use, clear error when the extra or key is missing).
- **FR-015**: The Docker image MUST keep the Anthropic client installed so switching
  providers in Docker is configuration-only.
- **FR-016**: The example configuration MUST show, commented, how to opt in to Claude
  and to a hosted embedding model, including the note that changing the embedding model
  needs a re-sync into a new or dropped table.

**Setup, docs and decisions**

- **FR-017**: A `make` target MUST guide first-time setup: how to install Ollama, pull
  the default chat and embedding models (doing so when Ollama is present), and how to
  raise the context window and timeout on CPU-only machines. It MUST NOT require
  administrator rights or a package manager.
- **FR-018**: The README Quick start MUST lead with the local stack, state the speed and
  quality trade-off of local 8B models, show the Claude opt-in, and include upgrade notes
  for installs built with the previous defaults (re-sync).
- **FR-019**: A new ADR MUST record the local-first default and how it amends ADR 0010's
  default provider; ADR 0010's provider design (the `LLM` protocol, grounded prompt,
  checked citations) is unchanged.

**Testing**

- **FR-020**: No automated test MUST require a running model server or network access;
  the "not reachable", "model not pulled", timeout and context-window behaviours MUST be
  covered with fakes or mock transports.
- **FR-021**: Tests that rely on the old defaults MUST select their embedder and model
  explicitly, so the suite's behaviour does not depend on the default.

### Key Entities

- **Model settings (`llm`)**: provider, model, address, key variable, timeout, retries,
  and the model's context window (`context_tokens`). Defaults change; meaning of each field does not.
- **Embedding settings (`embeddings`)**: provider, model, dimensions, address, key
  variable, batch size, whether to send the size. Defaults change to the local model.
- **Model error kinds**: unreachable server, model not available, timeout, prompt too
  long for the model's window — each with a user-facing message and status.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A new user following only the README Quick start on a machine with Ollama
  installed reaches a cited answer with zero API keys and zero configuration edits.
- **SC-002**: With the default configuration, 100% of model traffic during sync, search
  and question answering goes to the configured local address (verified by capture).
- **SC-003**: Each of the four first-run failures (server not running, chat model not
  pulled, embedding model not pulled, model too slow) produces a message that names the
  cause and the fix in one line; none produces an unhandled error.
- **SC-004**: On a CPU-only machine comparable to the one used on 2026-12-31 (40–80 s per
  answer), questions under the default configuration complete without timing out.
- **SC-005**: With the server's window at least `llm.context_tokens`, no prompt is
  truncated (prompts are sized to fit); with a smaller server window, a truncation of the
  size seen with Ollama's 4k default under the default budget yields the error, never an
  answer. Tests show both.
- **SC-006**: Existing configuration files that name hash embeddings or the Anthropic
  provider behave identically before and after the change (verified by the existing test
  suite with explicit settings); files naming `provider: openai` without an address get
  the documented local default (FR-005).
- **SC-007**: The full automated test suite passes with no model server running and no
  network access.

## Assumptions

- Ollama is installed by the user, natively on the host (owner decision), from its
  official release; OpenRAG does not install it. On Macs this uses the GPU; on machines
  without a usable GPU answers take tens of seconds.
- Ollama's OpenAI-compatible endpoints are used for both chat and embeddings, so the
  existing OpenAI-compatible adapters are reused rather than adding an Ollama-specific
  provider, unless planning shows a native call is needed (for example to detect a
  missing model or set the context window).
- `nomic-embed-text` produces 768-dimension vectors; the embedding-model check from #22
  already detects tables built with another model or size.
- Local 8B models are less accurate than hosted frontier models: in the 2026-12-31 run,
  one of four answers was half right (it paraphrased a decorator as "implement the
  protocol") although the right passage was retrieved and cited. This feature does not
  try to improve answer quality; the README states the trade-off and how to choose a
  larger local model or Claude.
- Permission rules are unchanged: only the caller's retrieved passages are sent, now to
  a local model instead of a hosted one (Principle I).
- The `openrag search --path` CLI demo keeps using hash embeddings, so it still works
  with no model server.
- Streaming answers (#30) are out of scope.
