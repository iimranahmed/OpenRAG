# Quickstart: validate persisted sync state

Prerequisites: `make up` (API + Postgres, see deploy/), a `files` source
named `docs` in `openrag.yaml`.

1. **Restart without re-sync (US1)**
   `curl -XPOST localhost:8000/v1/sources/docs/sync` → `documents: N`.
   `docker compose restart api`, then sync again → `documents: 0`.
   Touch one file, sync → `documents: 1`. `?full=true` → `documents: N` again.
2. **Status after restart (US2)**: `curl localhost:8000/v1/sources` → `last_sync` shows
   the time and counts of the last sync, also after `docker compose restart api`.
3. **Rebuild resets (US3)**: `docker compose exec postgres psql -U openrag -c 'DROP TABLE
   openrag_chunks'`, restart the API, sync → `documents: N` (full), search finds content.
4. **Concurrent syncs (US3)**: start two syncs of a large source at once → one returns
   the result, the other `423`.
5. **Tests**: `make test` (unit) and `make test-integration` (real pgvector).
