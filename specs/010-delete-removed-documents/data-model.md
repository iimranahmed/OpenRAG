# Data Model: Remove Chunks of Deleted Source Documents

## SyncResult (additive)

| Field | Type | Default | Notes |
|---|---|---|---|
| `deleted` | int | 0 | documents removed in this sync (ids no longer present at the source) |

## Connector (optional method)

| Method | Returns | Meaning |
|---|---|---|
| `document_ids()` | `set[str] \| None` | ids currently at the source; `None` (or absent) = cannot enumerate → no deletions |

`FilesConnector` / `GitConnector`: ids from `_paths()` (`<name>:<rel path>`).
Stub connectors: method absent.

## ChunkStore (new method)

| Method | Returns | Notes |
|---|---|---|
| `document_ids(prefix: str = "")` | `set[str]` | distinct document ids held, optionally limited to ids starting with `prefix` |

pgvector: `SELECT DISTINCT document_id FROM {table} WHERE starts_with(document_id, %s)`.
Memory stores: scan `_chunks`.

## Deletion rule

`stale = store.document_ids(prefix=f"{connector.name}:") - present` → `delete_document(id)`
on every store, `deleted += 1` per id.
