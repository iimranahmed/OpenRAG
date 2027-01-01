# 0012. Local models by default: Ollama for answers and embeddings, Claude optional

- **Status:** Accepted
- **Date:** 2027-01-01
- **Related:** [#32](https://github.com/iimranahmed/OpenRAG/issues/32), [spec 014](../../specs/014-local-first-models/spec.md), amends [ADR 0010](0010-answer-generation.md)'s default provider, [#22](https://github.com/iimranahmed/OpenRAG/issues/22)

## Context

ADR 0010 made Claude the default answer model and kept the offline `hash` embedder as
the default for embeddings. So a new install either needed an API key and sent the
caller's passages to a hosted service, or answered nothing and searched by word matches
only. That rules OpenRAG out for private or air-gapped content until someone configures
models. The project owner decided (2026-12-29) that a fully local stack should be the
default, with Claude as an opt-in. A real-model run of the answer pipeline on
2026-12-31 (Ollama, `llama3.1:8b`, CPU-only Intel Mac) showed what that default has to
handle: 40–80 s per answer, and Ollama silently cutting prompts longer than its default
context window.

## Decision

- **Defaults:** answers from `llama3.1:8b` and embeddings from `nomic-embed-text`
  (768 dimensions), both served by Ollama running natively on the host (GPU on Macs),
  keyless, at `http://localhost:11434/v1`. Code, `openrag.yaml.example` and Docker Compose
  agree.
- **No Ollama-specific provider.** Both go through the existing OpenAI-compatible
  adapters (ADR 0010's `LLM` protocol and the `Embedder` protocol), so vLLM, LM Studio and
  hosted OpenAI keep the same code path.
- **Defaults follow the provider a file names.** `llm.provider: anthropic` keeps
  `claude-sonnet-5-5` (and a 200,000-token window); `embeddings.provider: hash` keeps 256
  dimensions. Explicit values always win. An empty `base_url` means the local default, so
  one `${OLLAMA_BASE_URL}` serves the host (unset) and Docker (Compose sets
  `host.docker.internal`, with a `host-gateway` entry for Linux).
- **The prompt must fit the window.** New `llm.context_tokens` (16384 by default, matching
  `OLLAMA_CONTEXT_LENGTH`) caps the passages at a low 3-characters-per-token estimate.
  When a reply's `usage.prompt_tokens` is below 60% of the bytes-÷-4 estimate of what was
  sent, the reply is refused with a 502 naming `OLLAMA_CONTEXT_LENGTH`. Without the
  model's tokenizer this can't catch a cut of less than ~40%; that limit is documented.
- **Clear errors, no silent fallback.** An unreachable server is 503 naming the address
  ("Is Ollama running?"); a model that isn't pulled is 503 with the `ollama pull`
  command; timeouts name their setting. Embedding failures are 503 on sync, search and
  query; search does not quietly fall back to keyword-only results.
- **Timeouts for CPU machines:** `llm.timeout_seconds` 300 (was 30), new
  `embeddings.timeout_seconds` 120 (was a fixed 60).
- **Tests never need a model server.** A test fixture fails any real request to port
  11434; adapters are tested with mock transports.

## Consequences

- A new install needs Ollama and two model pulls (`make models`), but no account, key or
  outside traffic.
- Answers on CPU-only machines are slow, and an 8B model is less accurate than Claude;
  the README says so and shows how to switch.
- Installs that relied on the old defaults must re-sync: the #22 check refuses the old
  hash table with the fix named. Configs with `provider: openai` for hosted OpenAI but
  no `base_url` now point at the local server and must write it.
- Claude remains a configuration change; the Docker image keeps its SDK installed.
