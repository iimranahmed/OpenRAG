# Contract: sync result with skipped files

Returned by `POST /v1/sources/{name}/sync` (and by `ingest()` to the CLI).
Additive change: existing fields are unchanged.

```json
{
  "source": "my-repo",
  "documents": 41,
  "chunks": 212,
  "cursor": "1798469760.46|access=f1b57b4b80ab",
  "skipped_count": 3,
  "skipped": [
    {"path": "docs/diagram.png", "reason": "binary"},
    {"path": "dist/app.tar.gz", "reason": "binary"},
    {"path": "secrets/key.pem", "reason": "unreadable"}
  ]
}
```

- `skipped` lists at most 50 entries; `skipped_count` is always the full total.
- `reason` is `binary` or `unreadable`. A folder that can't be listed or entered is
  reported once, with a trailing `/` (e.g. `{"path": "private/", "reason": "unreadable"}`).
- A sync with nothing skipped returns `"skipped_count": 0, "skipped": []`.
- Skipped files never cause an error status; the endpoint fails only for whole-source
  problems (unknown source → 404; connector not implemented → 501; a git source whose
  repository can't be listed → 500). A files source with a missing folder returns
  0 documents (existing behaviour, unchanged).

## Log

One WARNING per skipped file: `source <name>: skipped <path> (<reason>)`, with the OS
error appended for `unreadable`.
