# Data Model: Persist Sync State Across Restarts

## SyncState (per source, per index)
| Field | Type | Rules |
|---|---|---|
| `source` | text, primary key | The configured source name. |
| `cursor` | text, nullable | Opaque position returned by the connector (e.g. `<mtime>\|access=<fp>[\|retry=…]`). Null when the connector returns none. |
| `synced_at` | timestamptz | When the last *successful* sync finished; database clock (R7). |
| `documents` | int ≥ 0 | Documents processed by that sync. |
| `chunks` | int ≥ 0 | Chunks written by that sync. |
| `skipped` | int ≥ 0 | Files skipped by that sync. |
| `settings` | text, nullable | Fingerprint of the source's type, options and access plus the indexing version, as of that sync. A different current value means the cursor is ignored and the next sync is full (review of #36). |

**Lifecycle**: absent (never synced) → written by each successful sync (upsert, replaces
the row) → removed with all others when its index's chunk table is created anew (R2).
A failed sync leaves the row unchanged.

## Table: `<chunk table>_sync_state`
Created with the chunk table (reset if left over), or on its own when missing next to an
existing chunk table. Not altered at startup otherwise (Principle IV).

## Lock (not stored)
Advisory lock key `openrag:sync:<chunk table>:<source>`, held for one sync (R4), on its
own connection with `idle_session_timeout` off and TCP keepalives on, since it sits idle
until the save (#53).
