# Quickstart: Remove Chunks of Deleted Source Documents

## What changes for an operator

Nothing to configure. After a sync, documents that are no longer present at the source
(deleted file, renamed file, file removed from git) have their chunks removed from
every store. The sync result now reports `deleted`.

```json
{"source": "docs", "documents": 3, "chunks": 12, "cursor": "...", "deleted": 1}
```

## Verify locally

```bash
# 1. index a folder with two files, then delete one and sync again
curl -X POST localhost:8000/v1/sources/docs/sync
rm docs/removed.md
curl -X POST localhost:8000/v1/sources/docs/sync   # -> "deleted": 1
curl -X POST localhost:8000/v1/search -H 'Content-Type: application/json' \
     -d '{"query": "text from the removed file"}'  # -> []
```

## What does NOT delete anything

- A connector that cannot list its source (the Jira/Confluence/database stubs).
- A sync that fails (a missing folder returns 409 and removes nothing).
- A file that is skipped as binary/unreadable — it still exists at the source.

## Tests

```bash
pytest -q tests/test_connectors.py tests/test_api.py
OPENRAG_TEST_PG_URL=... pytest -q tests/test_pgvector.py
```
