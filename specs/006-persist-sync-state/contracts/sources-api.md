# Contract: Sources API changes

## GET /v1/sources
Each item gains `last_sync` (null when never synced, or when the index was rebuilt since):
```json
[
  {"name": "docs", "type": "files", "cursor": "1767000000.0|access=3f2a…",
   "last_sync": {"at": "2026-12-30T10:15:02.123456+00:00",
                 "documents": 12, "chunks": 77, "skipped": 1}},
  {"name": "repo", "type": "git", "cursor": null, "last_sync": null}
]
```
`cursor` keeps its meaning and is now also present after a restart.

## POST /v1/sources/{name}/sync[?full=true]
- Unchanged response body (`SyncResult`).
- Without `full`, continues from the stored position, also after a restart.
- `full=true` ignores the stored position; the new one is stored afterwards.
- Without `full`, the stored position is also ignored when the source's settings
  (type, options, access) or OpenRAG's indexing version changed since it was stored.
- **New `423 Locked`** when a sync of the same source is already running (on any
  instance sharing the index): `{"detail": "A sync of source 'docs' is already in progress"}`.
  (`409` stays reserved for "the source itself needs fixing", spec 004.)
- **New `503 Service Unavailable`** when the sync ran but its position couldn't be saved
  safely: its lock's database connection was lost, or the index was rebuilt meanwhile.
  The previous position stays; run the sync again.
- **`503 Service Unavailable`** also when the database refused the connection the lock
  needs (most often `max_connections`, #53): the sync doesn't start, and the message
  names what to check (`max_connections`, syncs running at once).
- On any error (4xx/5xx) the stored position and `last_sync` are unchanged.
