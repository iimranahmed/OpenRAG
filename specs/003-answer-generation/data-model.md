# Data Model: Answer Generation with Citations

**Feature**: [spec.md](./spec.md) · **Research**: [research.md](./research.md)

No database schema change. Chunk metadata (JSON) gains keys; the API models already
exist and are tightened.

## QueryRequest (existing, tightened)

| Field | Type | Rules |
|---|---|---|
| `question` | string | Required; 1–2,000 characters after trimming. |
| `sources` | list of string or null | Optional; every name must be a configured source. |
| `stream` | boolean | Default `false`; `true` is rejected in this version (#30). |

## Answer (existing)

| Field | Type | Rules |
|---|---|---|
| `answer` | string | Generated text with markers `[1]`…`[m]`, or the standard no-answer message. |
| `citations` | list of `Citation` | One per cited document, numbered 1..m in order of first appearance; empty for no-answer. |
| `latency_ms` | integer ≥ 0 | Time from request to response. |

Invariant: the set of marker numbers in `answer` equals `{c.id for c in citations}`.

## Citation (existing)

| Field | Type | Rules |
|---|---|---|
| `id` | integer ≥ 1 | The marker number. |
| `document_id` | string | A document that had at least one passage in the prompt. |
| `title` | string | Document title (chunk metadata `title`; fallback: breadcrumb's first segment). |
| `source` | SourceType | Source type (chunk metadata `source`; fallback: the configured source's type). |
| `url` | string or null | Chunk metadata `url` when present. |

## Chunk.metadata (added keys)

| Key | Value | Written by |
|---|---|---|
| `title` | `Document.title` | `TextChunker` |
| `url` | `Document.url` (may be null) | `TextChunker` |
| `source` | `Document.source` (type) | `TextChunker` |
| `source_name` | `Document.source_name` | `TextChunker` |

## ModelConfig / `llm` settings (added fields)

| Field | Default | Used by |
|---|---|---|
| `provider` | `anthropic` | both (`anthropic` \| `openai`) |
| `model` | `claude-sonnet-5-5` | both |
| `max_tokens` | 4096 | both |
| `timeout_seconds` | 30 | both |
| `max_retries` | 1 | both |
| `effort` | `medium` | Anthropic (`low`…`max`) |
| `fallbacks` | `true` | Anthropic (server-side refusal fallbacks) |
| `temperature` | 0.1 (existing) | OpenAI-compatible only |
| `base_url` | `https://api.openai.com/v1` | OpenAI-compatible |
| `api_key_env` | `OPENAI_API_KEY` | OpenAI-compatible (Anthropic uses the SDK's own resolution); if set but the variable is empty, nothing is sent and the error says so |
| `token_param` | `max_tokens` | OpenAI-compatible: `max_tokens` (Ollama, vLLM) or `max_completion_tokens` (newer OpenAI reasoning models) |
| `send_temperature` | `true` | OpenAI-compatible: turn off for models that reject `temperature` |

## GenerationConfig (new, `generation:` in openrag.yaml)

| Field | Default | Rules |
|---|---|---|
| `max_passages` | 8 (= `retrieval.rerank_top_k`) | ≥ 1 |
| `max_context_chars` | 24,000 | ≥ 1,000 |

## Prompt (internal)

Documents 1..k in ranking order, each with its passages (in ranking order); only
`ScoredChunk`s returned by the permission-aware retriever for this caller.
