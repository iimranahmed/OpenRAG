# Contract: Model and embedding errors on the API

Feature: [spec.md](../spec.md) · amends [spec 003 query-api.md](../../003-answer-generation/contracts/query-api.md)

Every error body is FastAPI's `{"detail": "<message>"}`. Messages are one line, name the
cause and the fix, and never contain prompts, document text or keys (FR-013).

## `POST /v1/query`

| Situation | Status | `detail` (example with defaults) |
|---|---|---|
| Model server unreachable | **503** (was 502) | `Could not reach the language model at http://localhost:11434/v1. Is Ollama (or the configured server) running?` |
| Chat model not available | 503 | `Model 'llama3.1:8b' is not available at http://localhost:11434/v1. For Ollama, run: ollama pull llama3.1:8b` |
| No reply in time | 504 | `The language model did not answer within 300 s; raise llm.timeout_seconds` |
| Server truncated the prompt | 502 | `The model server cut the prompt to 4096 tokens (sent about 6100). Raise its context window to at least llm.context_tokens (16384); for Ollama set OLLAMA_CONTEXT_LENGTH=16384 and restart it` |
| Query embedding failed (embedder unreachable / model missing / timeout) | 503 | same messages as for search, below |
| Everything else | unchanged from spec 003 | — |

## `POST /v1/search` and `POST /v1/sources/{name}/sync`

| Situation | Status | `detail` |
|---|---|---|
| Embedding server unreachable | 503 | `Could not reach the embedding model at http://localhost:11434/v1. Is Ollama (or the configured server) running?` |
| Embedding model not available | 503 | `Embedding model 'nomic-embed-text' is not available at http://localhost:11434/v1. For Ollama, run: ollama pull nomic-embed-text` |
| Embedding timeout | 503 | `The embedding model did not answer within 120 s; raise embeddings.timeout_seconds` |

A sync that fails this way does not advance the source's sync position (spec 006 when
merged; the in-memory cursor today).

## Unchanged guarantees

- `GET /v1/health` returns 200 while the model server is down; startup never contacts a
  model (Principle IV).
- With `embeddings.provider: hash`, search and sync never contact a model server.
- `llm.provider: anthropic` errors are exactly as in spec 003.
