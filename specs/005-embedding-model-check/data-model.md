# Data Model: Detect an Embedding Model Change

## Embedder (protocol, changed)
| Member | Change |
|---|---|
| `identity: str` | **New.** `hash` for the offline embedder; `<provider>/<model>` for OpenAI-compatible ones. |

## Index model record (new)
| Where | Value |
|---|---|
| Comment on the chunk table's `embedding` column | `openrag:embedder=<identity>`; written only when the table is created. |

## Startup outcomes
| Record | Configured identity | Result |
|---|---|---|
| present, equal | — | start |
| present, different | — | `SchemaMismatchError` naming both (and the size, if it differs too) |
| absent (older index) | — | start + warning; nothing written |
