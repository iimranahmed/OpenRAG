# Quickstart: Reranking of Retrieved Chunks

## Enable it

```yaml
# openrag.yaml
reranker:
  provider: openai
  model: bge-reranker-v2-m3
  base_url: http://localhost:8080/v1   # any OpenAI-compatible /rerank endpoint
  api_key_env: ""                      # "" for a server that needs no key

retrieval:
  top_k: 50
  rerank_top_k: 8
```

Leave `reranker` unset (or `null`) to keep today's behaviour: fusion order, no call.

## What you get

- `POST /v1/search` returns the fused candidates reordered by the reranker's
  relevance score, capped at `rerank_top_k`.
- Permissions are unchanged: the reranker only sees the chunks your retrieval
  already filtered for the caller, and it can only return a subset of them.
- If the reranker endpoint fails, the search fails with a clear `RerankError`
  naming the reranker — it does not silently fall back to the fused order.

## Tests

```bash
pytest -q tests/test_reranker.py tests/test_vector_and_hybrid.py
```

No network or database needed: the adapter is tested with an injected httpx mock
transport, and the retriever with a fake reranker.
