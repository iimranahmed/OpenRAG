# Data Model: Fetch a Document and Its Chunks

## ChunkStore (new method)

| Method | Returns |
|---|---|
| `document_chunks(document_id, principal)` | `list[Chunk]` the principal may see for that document, ordered by `(position, id)` |

## Response: `GET /v1/documents/{id}`

```json
{"id": "docs:notes.md",
 "chunks": [{"id": "docs:notes.md#0", "document_id": "docs:notes.md", "position": 0,
             "parent_id": "docs:notes.md", "content": "...",
             "metadata": {"path": "notes.md", "breadcrumb": "..."},
             "acl": {"public": true, "users": [], "groups": []}}]}
```

| Status | When |
|---|---|
| 200 | at least one caller-visible chunk |
| 404 | unknown id, or no chunk the caller may see (identical body) |
