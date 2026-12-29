# Contract: errors for configuration and source mistakes

## Startup (API and CLI)

| Mistake | Result | Message (essence) |
|---|---|---|
| Duplicate source names | refuses to start | `Duplicate source names: docs, repo (each name must be unique)` |
| `OPENRAG_CONFIG` / `--config` names a missing file or a folder | refuses to start | `Configuration file not found: /etc/openrag/openrag.yml (resolved: …)` |
| Config file exists but can't be read | refuses to start | `Configuration file can't be read: <path> (<reason>)` |
| No explicit path, no `./openrag.yaml` | starts with defaults | (unchanged) |
| `OPENRAG_CONFIG` set but empty | treated as unset | (default location) |

`openrag serve` checks the configuration before starting the server, so these print one
line (`Error: …`) and exit 1, like `openrag sources`.

## `POST /v1/sources/{name}/sync`

| Situation | Status | Body |
|---|---|---|
| Folder/repository missing, not a folder, unreadable, not a Git repo, Git missing | **409** | `{"detail": "Source 'docs': /data/docs does not exist"}` |
| Existing but empty folder/repository | 200 | `"documents": 0` |
| Unknown source name | 404 | (unchanged) |
| Connector not implemented | 501 | (unchanged) |

No stack trace in any response. On 409 the source's cursor and indexed content are unchanged.

## CLI

`openrag search QUERY --path DIR` with a missing folder: exit status 1, message on stderr
naming the folder. `openrag sources --config FILE` with a missing file: exit status 1,
message naming the file.
