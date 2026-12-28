# Quickstart: validating answer generation

**Feature**: [spec.md](./spec.md) · **Contract**: [contracts/query-api.md](./contracts/query-api.md)

## 1. Automated checks (no API key needed)

```bash
make lint typecheck
make test
make test-integration     # end-to-end /v1/query against real pgvector with a fake model
```

## 2. With a real model

```bash
pip install -e ".[postgres,anthropic]"   # the Docker image includes it
ant auth login   # or set ANTHROPIC_API_KEY in .env (Docker needs the .env key)
make up && curl -X POST localhost:8000/v1/sources/local-docs/sync
curl -s -X POST localhost:8000/v1/query -H 'Content-Type: application/json' \
     -d '{"question": "How do I register a new connector?"}'
```

Expected: an answer with `[1]`-style markers and citations naming
`connectors/writing-a-connector.md`.

## 3. Behaviour checks

- Without credentials: `/v1/query` → 503 naming `ANTHROPIC_API_KEY`; `/v1/search` still works.
- `{"question": "…", "stream": true}` → 400 mentioning #30.
- A question the docs don't cover (e.g. "What is the cafeteria menu?") → the no-answer
  message, `citations: []`.
- Restricted source (`access: {groups: [eng]}`): ask as `bob` → nothing from it is cited.

## 4. Local model (OpenAI-compatible)

```yaml
llm: {provider: openai, model: llama3.1, base_url: "http://localhost:11434/v1", api_key_env: ""}
```

Same checks as step 2.
