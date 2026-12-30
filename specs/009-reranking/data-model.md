# Data Model: Reranking of Retrieved Chunks

## Configuration (existing, now used)

| Field | Type | Default | Notes |
|---|---|---|---|
| `reranker` | `RerankerConfig \| None` | `None` | off unless configured |
| `reranker.provider` | str | `"openai"` | only `openai` (OpenAI-compatible `/rerank`) implemented |
| `reranker.model` | str | `"bge-reranker-v2-m3"` | sent in the request body |
| `reranker.base_url` | str | `"https://api.openai.com/v1"` | |
| `reranker.api_key_env` | str | `"OPENAI_API_KEY"` | `""` for a local server that needs no key |
| `retrieval.rerank_top_k` | int | `8` | result cap after reranking (existing field, first real use) |

## Reranker contract (existing protocol)

`Reranker.rerank(query, chunks, top_k) -> list[ScoredChunk]` — returns a reordered
subset of the given `chunks`; no chunk the caller did not pass is ever returned.

## Request / response (OpenAI-compatible)

`POST {base_url}/rerank`:

```json
{"model": "bge-reranker-v2-m3", "query": "...", "documents": ["chunk text", "..."], "top_n": 8}
```

Response `{"results": [{"index": 0, "relevance_score": 0.91}, ...]}`; `index` points
into `documents`. Unknown indices are ignored; a non-2xx status or a body without a
`results` list raises `RerankError`.
