# Data Model: Skip Binary and Unreadable Files Without Failing the Sync

**Feature**: [spec.md](./spec.md) · **Research**: [research.md](./research.md)

No database change.

## SkippedFile (new)

An item a connector left out of a sync.

| Field | Type | Rules |
|---|---|---|
| `path` | string | Path relative to the source root, `/`-separated (same form as `Document.title`). Required. |
| `reason` | enum `binary` \| `unreadable` | Required. `binary`: content contains a NUL byte. `unreadable`: reading it failed (permission, missing, I/O). |

## SyncResult (changed)

| Field | Type | Change |
|---|---|---|
| `source`, `documents`, `chunks`, `cursor` | unchanged | |
| `skipped_count` | integer ≥ 0 | **New.** Total skipped in this sync. |
| `skipped` | list of `SkippedFile` | **New.** The first `min(skipped_count, 50)` skipped files, in sync order. |

Invariant: `len(skipped) == min(skipped_count, 50)`.

## Connector protocol (changed)

| Member | Change |
|---|---|
| `skipped() -> list[SkippedFile]` | **New.** Items left out by the most recent `fetch()`; empty before the first fetch. |

## Indexed content (invariant)

`Document.content` from files and git sources never contains `\x00` (FR-005).
