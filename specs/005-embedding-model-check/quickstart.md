# Quickstart: validating the embedding model check

```bash
make lint typecheck && make test && make test-integration
```

Expected: the new pgvector tests pass (same-size model change refused, provider change
refused, unchanged model OK, new table records the model, old table warns).
