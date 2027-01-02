# Contract: Sources API and startup log

## GET /v1/sources

Each item gains `settings_applied` (always present):

```json
[
  {"name": "ledger", "type": "files", "cursor": "1767000000.0|access=3f2a…",
   "last_sync": {"at": "2027-01-02T10:15:02.123456+00:00",
                 "documents": 12, "chunks": 77, "skipped": 0},
   "settings_applied": false},
  {"name": "repo", "type": "git", "cursor": null, "last_sync": null,
   "settings_applied": false},
  {"name": "docs", "type": "files", "cursor": "1767000100.0|access=9c1d…",
   "last_sync": {"at": "2027-01-02T10:16:40.000000+00:00",
                 "documents": 3, "chunks": 9, "skipped": 0},
   "settings_applied": true}
]
```

- `settings_applied: true` exactly when the source's last successful sync was made with
  its current settings (type, options, access, OpenRAG's indexing version; with spec 016
  also the sync account). Otherwise `false`, including when no sync is recorded.
- Read per request: a successful `POST /v1/sources/{name}/sync` on any instance sharing
  the index makes it `true` in the next listing.
- Other fields and status codes unchanged. With spec 017 the endpoint is admin-only; this
  field adds nothing to protect.

## POST /v1/sources/{name}/sync

Unchanged. (Internally it decides "continue from the cursor" with the same comparison
that drives `settings_applied`.)

## Startup log

After the index is open and before requests are served, one `WARNING` (logger
`openrag.api.app`) per configured source that isn't applied, nothing for the others:

```
Source 'ledger': settings (including access) changed since its last sync at 2027-01-02T10:15:02.123456+00:00; content indexed before may still have the old access. Sync it: POST /v1/sources/ledger/sync
Source 'repo': no sync is recorded for it; content indexed earlier (e.g. by an older version) may not reflect its current settings (including access). Sync it: POST /v1/sources/repo/sync
```

- "(including access)" / "the old access" only for sources with an `access` block;
  otherwise "settings" / "the old settings".
- Never contains the fingerprint, access users/groups, or secrets.
