# Quickstart: validating local-first models

Feature: [spec.md](./spec.md) · contracts: [configuration](./contracts/configuration.md),
[errors](./contracts/errors-api.md)

## Automated (no model server, no network)

```bash
make test lint typecheck
make test-integration          # pgvector; still no model server
```

Expected: all pass with nothing listening on port 11434. The guard fixture fails any test
that tries to reach the default model address (research R8).

## Manual: the default local stack (SC-001, SC-002, SC-004)

Prerequisites: Ollama installed from ollama.com (app or release archive).

```bash
make models                                   # pulls llama3.1:8b and nomic-embed-text
OLLAMA_CONTEXT_LENGTH=16384 ollama serve      # or restart the Ollama app with it set
cp openrag.yaml.example openrag.yaml          # unchanged
make up                                       # API in Docker, reaches Ollama on the host
curl -X POST localhost:8000/v1/sources/local-docs/sync
curl -X POST localhost:8000/v1/query -H 'Content-Type: application/json' \
     -d '{"question": "How do I register a new connector?"}'
```

Expected: the sync reports documents and chunks; the query returns an answer with at
least one citation to `local-docs:`; no API key set. On a CPU-only machine the answer
takes up to ~80 s and does not time out. Optional: capture traffic (e.g. `tcpdump -i any
not host 127.0.0.1 and not net 172.16.0.0/12`) and see no external model traffic.

Outside Docker: `make api` instead of `make up` (start Postgres first, see README).

## Manual: first-run errors (SC-003)

| Do | Expect |
|---|---|
| Stop Ollama; ask a question | 503 naming `http://…:11434/v1`, "Is Ollama … running?" |
| Stop Ollama; sync or search | 503 naming the embedding address |
| `ollama rm llama3.1:8b`; ask | 503 "…run: ollama pull llama3.1:8b" |
| `ollama rm nomic-embed-text`; sync | 503 "…run: ollama pull nomic-embed-text" |
| Start Ollama without `OLLAMA_CONTEXT_LENGTH`, set `generation.max_context_chars: 40000`, ask a broad question | 502 naming `OLLAMA_CONTEXT_LENGTH`; no answer returned |
| Stop Ollama; `curl localhost:8000/v1/health` | 200 |

## Manual: opt in to Claude (US3)

Set in `openrag.yaml`: `llm: {provider: anthropic}`; put `ANTHROPIC_API_KEY` in `.env`;
`docker compose -f deploy/docker-compose.yml restart api`; ask again. Expected: Claude
answers with citations; no image rebuild.

## Manual: upgrade from hash embeddings (US4)

With a table built by `provider: hash`, switch `embeddings` to the default and restart.
Expected: startup refuses with the #22 "built with another embedding model" message;
drop the table (or set a new `vector_store.table`), restart, sync again.
