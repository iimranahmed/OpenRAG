# Contract: Default configuration

Feature: [spec.md](../spec.md) · fields in [data-model.md](../data-model.md)

## What a missing section means

| Section absent | Behaves as |
|---|---|
| `llm` | `provider: openai`, `model: llama3.1:8b`, `base_url: http://localhost:11434/v1`, `api_key_env: ""`, `timeout_seconds: 300`, `context_tokens: 16384`, `max_tokens: 4096` |
| `embeddings` | `provider: openai`, `model: nomic-embed-text`, `dimensions: 768`, `base_url: http://localhost:11434/v1`, `api_key_env: ""`, `send_dimensions: false`, `timeout_seconds: 120` |

## Provider-dependent defaults (explicit settings always win)

| Written in the file | Model default | Other defaults |
|---|---|---|
| `llm.provider: anthropic` | `claude-sonnet-5-5` | as spec 003 |
| `llm.provider: openai` | `llama3.1:8b` | local `base_url`, keyless |
| `embeddings.provider: hash` | `hash` | `dimensions: 256` |
| `embeddings.provider: openai` | `nomic-embed-text` | local `base_url`, keyless, `dimensions: 768`, `send_dimensions: false` |

## `base_url` and `OLLAMA_BASE_URL`

`openrag.yaml.example` contains, for both `llm` and `embeddings`:

```yaml
base_url: ${OLLAMA_BASE_URL}   # empty → http://localhost:11434/v1
```

| Where OpenRAG runs | `OLLAMA_BASE_URL` | Effective address |
|---|---|---|
| Host (`make api`, CLI) | unset | `http://localhost:11434/v1` |
| Docker (`make up`) | set by `deploy/docker-compose.yml` | `http://host.docker.internal:11434/v1` (also on Linux via `host-gateway`) |
| Anywhere | set by the user | that address |

## Validation at load (fails startup with the setting named)

- `llm.context_tokens` must exceed `llm.max_tokens` plus the prompt allowance.
- Existing checks (#22 embedding model/size vs table, spec 004 fail-loud config) unchanged.

## Docker image

Keeps the `anthropic` extra installed, so `llm.provider: anthropic` needs only a
configuration change and `ANTHROPIC_API_KEY` in `.env`.
