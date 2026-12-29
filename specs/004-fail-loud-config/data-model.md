# Data Model: Configuration and Source Mistakes Fail Loudly

**Feature**: [spec.md](./spec.md) · **Research**: [research.md](./research.md)

No storage change.

## OpenRAGConfig (changed validation)

| Field | Rule |
|---|---|
| `sources[].name` | **New:** unique across `sources` (exact, case-sensitive). Violations: one error listing every duplicated name. |

## Configuration location (behaviour)

| Location | File missing / not a file | File unreadable |
|---|---|---|
| Explicit (`load_config(path)`, `OPENRAG_CONFIG`, `--config`) | `ConfigFileError` naming the path | `ConfigFileError` |
| Implicit default (`openrag.yaml` in the working directory) | built-in defaults (unchanged) | `ConfigFileError` |

## SourceUnavailable (new error)

| Field | Meaning |
|---|---|
| `source` | Source name. |
| `path` | The configured path (as resolved). |
| `reason` | Short text: `does not exist`, `is not a folder`, `cannot be read`, `is not a Git repository: <git message>`, `Git is required but not installed`. |

Message: `Source '<source>': <path> <reason>`. Raised before any document is yielded.
