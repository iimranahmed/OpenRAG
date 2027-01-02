# Research: Local-First Models

Feature: [spec.md](./spec.md) · Date: 2026-12-31

Each decision: what was chosen, why, and what else was considered. Inputs: issue #32's
owner decisions (2026-12-29), the clarifications of 2026-12-31, and the real-model run of
PR #31 on 2026-12-31 (Ollama 0.40.26, `llama3.1:8b`, CPU-only Intel Mac).

## R1. Talk to Ollama through its OpenAI-compatible endpoints

- **Decision**: Reuse the existing `openai` chat provider (`OpenAICompatibleLLM`) and the
  `openai` embeddings provider (`OpenAICompatibleEmbedder`) against
  `http://localhost:11434/v1`. No new provider name.
- **Rationale**: Both adapters already work with Ollama (the 2026-12-31 run used the chat
  adapter unchanged). Principle V: smallest change. Keeps every OpenAI-compatible server
  (vLLM, LM Studio, hosted OpenAI) on the same code path.
- **Alternatives**: An `ollama` provider using Ollama's native `/api/chat` and `/api/embed`
  (rejected with Q1 option B: Ollama-only code, a second adapter to maintain, for a
  context-window setting that R4 handles without it).

## R2. Defaults and how one config file serves Docker and the host

- **Decision**:
  - Code defaults: `llm.provider: openai`, `llm.model: llama3.1:8b`,
    `llm.base_url: http://localhost:11434/v1`, `llm.api_key_env: ""`;
    `embeddings.provider: openai`, `embeddings.model: nomic-embed-text`,
    `embeddings.dimensions: 768`, same `base_url`, `api_key_env: ""`,
    `send_dimensions: false`.
  - Defaults that only make sense for one provider follow the provider written in the
    file: `llm.provider: anthropic` with no `model` keeps `claude-sonnet-5-5`;
    `embeddings.provider: hash` with no `dimensions` keeps 256 and `model: hash`. So a
    file that names a provider but relies on its old defaults keeps working (FR-005).
  - `openrag.yaml.example` writes `base_url: ${OLLAMA_BASE_URL}` for both, and a
    `base_url` that expands to an empty string means "use the default"
    (`http://localhost:11434/v1`). `.env.example` documents `OLLAMA_BASE_URL`, commented.
  - `deploy/docker-compose.yml` sets `OLLAMA_BASE_URL: http://host.docker.internal:11434/v1`
    in the API service's `environment` (wins over `.env`) and adds
    `extra_hosts: ["host.docker.internal:host-gateway"]` so the name also resolves on Linux.
- **Rationale**: `${VAR}` expansion already exists, and unset variables expand to `""`
  (`config._expand_env`), so treating empty as default keeps the file working outside
  Docker with nothing set. Compose's `environment` overrides `env_file`, so Docker needs
  no edit. `host-gateway` is Docker's documented way to reach the host on Linux; Docker
  Desktop defines the name already, and the extra entry is harmless there.
- **Alternatives**: Separate example files for Docker and host (two files drift); reading
  `OLLAMA_HOST` directly in code (hidden configuration, against "config in openrag.yaml");
  running Ollama in Compose (owner decision: native host, GPU on Macs).
- **Note**: On Linux, Ollama listens on 127.0.0.1 by default, which the container can't
  reach through `host-gateway`; the docs say to set `OLLAMA_HOST=0.0.0.0` (or the bridge
  address) for Ollama. The error names the address tried (R5).

## R3. `send_dimensions: false` for the default embedder

- **Decision**: The default embedding config does not send `dimensions`.
- **Rationale**: `nomic-embed-text` has a fixed 768-dimension output; not sending the
  option avoids depending on whether a given Ollama version accepts it. The existing
  check that each vector has `embeddings.dimensions` entries still catches a mismatch.
- **Alternatives**: Send it (works on some versions, rejected by some servers; no gain).

## R4. Context window: size the prompt, then verify what the server counted (Q1 = A)

- **Decision**:
  - New setting `llm.context_tokens` (int, default 16384, must exceed
    `llm.max_tokens` + a fixed allowance for the system prompt and framing; checked when
    the configuration loads, so a bad value fails at startup with the setting named).
  - **Sizing**: the answerer's passage budget becomes
    `min(generation.max_context_chars, (context_tokens − max_tokens − overhead) × 3)`
    characters, where 3 characters per token is a deliberately low estimate (real
    English text with Llama 3's tokenizer is ~4), so prompts built to the budget fit.
    With the defaults (16384, 4096) the token-derived budget (~35,000 characters) is above
    the current 24,000, so default behaviour is unchanged; the budget only bites when a
    smaller window is configured.
  - **Verification** (OpenAI-compatible provider only): after each reply, read
    `usage.prompt_tokens`. If it is below 60% of an estimate of the tokens sent
    (UTF-8 bytes of system + prompt ÷ 4) and that estimate is above 1,024 tokens, treat
    the prompt as truncated and raise a new `LLMContextTruncated` error: "The model
    server cut the prompt to N tokens (sent about M). Raise its context window to at
    least llm.context_tokens (for Ollama: set OLLAMA_CONTEXT_LENGTH=16384 and restart
    it)". The reply is discarded, never returned. Replies without `usage` are accepted
    (not every server reports it).
  - Docs and `make models` tell users to start Ollama with `OLLAMA_CONTEXT_LENGTH=16384`.
- **Rationale**: Ollama's OpenAI-compatible endpoint can't set the window per request; it
  truncates silently and reports the truncated count in `usage.prompt_tokens`. Without a
  tokenizer OpenRAG can't know the exact count it sent, so the check uses ratio and
  floor values that can't misfire on normal text: tokenizers produce more tokens per byte
  for code and non-English text, never far fewer, so the check errs towards accepting.
  The 2026-12-31 prompts (1,224–1,426 tokens reported) pass it.
- **Known limit**: a prompt cut by less than ~40% isn't detected. Sizing (above) keeps
  prompts within `context_tokens`, so this only happens when the server's window is
  smaller than configured but more than ~60% of the prompt — documented in the README.
- **Alternatives**: Native `/api/chat` with `options.num_ctx` (Q1 option B, rejected);
  docs only with a smaller budget (Q1 option C, rejected: still silent); bundling a
  tokenizer (heavy dependency, model-specific).
- **Anthropic**: unaffected. Claude rejects over-long prompts with an error (spec 003
  maps it), and its window is far above the budget.

## R5. Errors for local servers

- **Decision**:
  - **Unreachable** (connection refused / DNS failure), chat: `LLMUnavailable` with
    status **503** (was 502) and message "Could not reach the language model at
    {base_url}. Is Ollama (or the configured server) running?".
  - **Model missing**, chat: HTTP 404 whose body mentions the model (Ollama:
    `model "llama3.1:8b" not found, try pulling it first`; OpenAI: `model_not_found`) →
    new `LLMModelMissing` → **503**, "Model 'llama3.1:8b' is not available at
    {base_url}. For Ollama, run `ollama pull llama3.1:8b`".
  - **Timeout**, chat: `LLMTimeout` → 504, message names `llm.timeout_seconds`.
  - **Embeddings**: new `openrag.embeddings.errors.EmbeddingUnavailable(message)`
    raised by `OpenAICompatibleEmbedder` for unreachable, timeout (names
    `embeddings.timeout_seconds`) and model missing (pull command with the embedding
    model). `/v1/search` and `/v1/sources/{name}/sync` map it to **503**. The CLI prints
    it as one line.
  - Messages never contain prompts, document text or keys (FR-013); details go to the
    log at warning level, as today.
- **Rationale**: 503 = "a dependency isn't ready, retry once fixed", matching FR-007..009.
  Spec 003's 502 for "unreachable" changes to 503 with a better message; 502 stays for
  "the provider failed or sent a bad reply".
- **Alternatives**: A start-up probe of Ollama (violates Principle IV: startup never
  contacts a model); a keyword-only fallback when embeddings are down (rejected,
  Principle V: no silent degraded mode).

## R6. Timeouts (Q2 = A)

- **Decision**: `llm.timeout_seconds` default 300 (was 30). New
  `embeddings.timeout_seconds` default 120 (was a hard-coded 60 in the embedder).
- **Rationale**: CPU-only answers took 40–83 s plus model load on the first request;
  300 s covers that with margin. Embedding batches of 64 chunks on CPU take seconds to
  tens of seconds; 120 s leaves room for the first-load delay. GPU users can lower both
  (documented).
- **Alternatives**: 120 s for answers (Q2 option B, rejected: first CPU load may exceed it).

## R7. First-time setup target

- **Decision**: `make models`: if `ollama` is on `PATH` (or `OLLAMA_BIN` is set), pull
  the chat and embedding models named in `openrag.yaml` (falling back to the defaults)
  and print how to start Ollama with `OLLAMA_CONTEXT_LENGTH=16384`; otherwise print
  install instructions per platform (the official app or release archive from
  ollama.com; no Homebrew or admin rights required). `make help` lists targets.
  The model names come from a small `openrag models` CLI subcommand that loads the
  configuration and prints the chat and embedding model names, so the Makefile doesn't
  parse YAML itself.
- **Rationale**: The 2026-12-31 install showed Homebrew can fail on Intel Macs without
  admin rights; the official archive works without either. Reading model names from the
  config keeps the target right after a user changes models.
- **Alternatives**: A script that installs Ollama (needs admin on some systems; out of
  scope per the assumptions).

## R8. Tests never need Ollama; tests stop depending on defaults

- **Decision**: Add a `conftest.py` helper that builds configs with
  `embeddings: hash` and a fake LLM, and update tests that construct `OpenRAGConfig()`
  with default embeddings to use it. New adapter tests use `httpx.MockTransport` for
  connection errors, 404 model-missing bodies (Ollama and OpenAI shapes), timeouts and
  `usage` values. A guard test asserts the suite never opens a socket to port 11434 (an
  autouse fixture that fails any real request to the default address).
- **Rationale**: FR-020/FR-021, Technical Constraints ("no API key / no network for tests").

## R9. ADR

- **Decision**: ADR 0012 "Local-first models by default" (0011 is taken by PR #36):
  records the default switch, R1's adapter reuse, the context-window check and the
  timeout defaults; amends ADR 0010's "default provider" only.
- **Rationale**: Constitution workflow step 3 — a cross-cutting default is project-wide.
