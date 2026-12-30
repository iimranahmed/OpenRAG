# Data Model: A Search Page Served by the API

No model change. The page consumes the existing `ScoredChunk` JSON from `/v1/search`.

## Page inputs

| Field | Maps to |
|---|---|
| query text | `POST /v1/search` body `query` |
| user (optional) | `X-OpenRAG-User` header (omitted when empty → `anonymous`) |
| groups (optional, comma-separated) | `X-OpenRAG-Groups` header (omitted when empty) |

## Result item rendered

| Source field | Rendered as |
|---|---|
| `chunk.metadata.title` / `breadcrumb` / `document_id` | result title (text) |
| `chunk.content` | snippet (text, first ~300 chars) |
| `score` | a number |
| `chunk.metadata.url` (if any) | a link (only http/https/file) |

## Page states

| State | Shown |
|---|---|
| loading | "Searching…" |
| 0 results | "No results" |
| error | the error (status/text) |
| results | the list above |
