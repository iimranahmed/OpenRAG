# Data Model: Local-First Models

Feature: [spec.md](./spec.md) · Research: [research.md](./research.md)

No database schema change. The changes are configuration fields (defaults and two new
fields) and error types. Field names are the `openrag.yaml` keys.

## LLMConfig (`llm`)

| Field | Type | Default (was) | Constraints / notes |
|---|---|---|---|
| `provider` | `anthropic` \| `openai` | `openai` (`anthropic`) | `openai` = any OpenAI-compatible server, Ollama by default |
| `model` | string | `llama3.1:8b` (`claude-sonnet-5-5`) | non-empty |
| `base_url` | string | `http://localhost:11434/v1` (`https://api.openai.com/v1`) | an empty value (e.g. an unset `${OLLAMA_BASE_URL}`) means the default; OpenAI-compatible only |
| `api_key_env` | string | `""` (`OPENAI_API_KEY`) | `""` = keyless local server |
| `timeout_seconds` | float | `300` (`30`) | > 0 |
| `context_tokens` | int | `16384` (new) | ≥ 1; MUST be greater than `max_tokens` + the prompt allowance (R4), else the configuration is rejected at load naming both settings |
| `max_tokens` | int | `4096` (unchanged) | ≥ 1 |
| `max_retries`, `temperature`, `effort`, `fallbacks`, `token_param`, `send_temperature` | — | unchanged | — |

Explicit values in a configuration file always win (FR-005). A file that sets
`provider: anthropic` but not `model` gets `llama3.1:8b`, which Claude would reject:
the default `model` therefore depends on `provider` — `anthropic` keeps
`claude-sonnet-5-5`, `openai` gets `llama3.1:8b`. The same applies to `base_url` and
`api_key_env`: when `provider: openai` is written with no `base_url`, the local default
applies (documented in the upgrade notes: hosted OpenAI users write
`base_url: https://api.openai.com/v1` and `api_key_env: OPENAI_API_KEY`).

## EmbeddingConfig (`embeddings`)

| Field | Type | Default (was) | Constraints / notes |
|---|---|---|---|
| `provider` | `hash` \| `openai` | `openai` (`hash`) | `hash` stays for tests and offline use |
| `model` | string | `nomic-embed-text` (`hash`) | — |
| `dimensions` | int | `768` (`256`) | must match the model's output (checked per vector) and the table (#22 check) |
| `base_url` | string | `http://localhost:11434/v1` (`https://api.openai.com/v1`) | empty = default |
| `api_key_env` | string | `""` (`OPENAI_API_KEY`) | — |
| `send_dimensions` | bool | `false` (`true`) | R3 |
| `timeout_seconds` | float | `120` (new; was hard-coded 60) | > 0 |
| `batch_size` | int | unchanged (64) | — |

`provider: hash` with no other fields keeps its old defaults (`model: hash`,
`dimensions: 256`), so existing hash configurations and their tables keep working.

## GenerationConfig (`generation`)

Unchanged fields. The effective passage budget becomes
`min(max_context_chars, (llm.context_tokens − llm.max_tokens − allowance) × 3)`
characters (R4).

## Error types

| Error | Module | Raised when | HTTP |
|---|---|---|---|
| `LLMUnavailable` (unreachable) | `generation.errors` | connection refused / DNS failure | **503** (was 502); message names `base_url`, asks whether Ollama is running |
| `LLMModelMissing` (new, subclass of `GenerationError`) | `generation.errors` | 404 naming the model | 503; names the model and `ollama pull <model>` |
| `LLMContextTruncated` (new) | `generation.errors` | `usage.prompt_tokens` < 60% of the estimate sent (estimate > 1,024) | 502; names `OLLAMA_CONTEXT_LENGTH` and `llm.context_tokens` |
| `LLMTimeout` | `generation.errors` | no reply within `timeout_seconds` | 504; message now names `llm.timeout_seconds` |
| `EmbeddingUnavailable` (new) | `embeddings.errors` | embedding server unreachable, timeout, or model missing | 503 on sync and search; names the address, `embeddings.timeout_seconds`, or `ollama pull <model>` |
