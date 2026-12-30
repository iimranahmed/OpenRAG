# Quickstart: Fetch a Document and Its Chunks

```bash
curl localhost:8000/v1/documents/docs:notes.md
curl localhost:8000/v1/documents/docs:guide/setup.md          # ids may contain /
curl localhost:8000/v1/documents/docs%3Anotes.md              # or be URL-encoded
```

With an identity (dev headers):

```bash
curl -H 'X-OpenRAG-User: alice' -H 'X-OpenRAG-Groups: payments' \
  localhost:8000/v1/documents/docs:ledger.md
```

- 200 → `{id, chunks}` (chunks ordered by position).
- 404 → the id doesn't exist **or** the caller may not see it — deliberately the same.

Tests: `pytest -q tests/test_api.py -k documents`
