# Data Model: Warn When a Source's Settings Haven't Been Applied by a Sync Yet

No stored data changes. Existing tables (`<chunk table>`, `<chunk table>_sync_state`)
are read only, never altered (Principle IV).

## SyncState (existing, spec 006)

Used as is. The field this feature reads:

| Field | Meaning here |
|---|---|
| `settings` | Fingerprint recorded by the last successful sync (`source_settings`). `NULL` or no row → not applied. |
| `synced_at` | Shown in the "changed since its last sync at …" warning. |

## Applied status (new, derived, never stored)

Per configured source, at the moment it is read:

```
applied = state is not None and state.settings == source_settings(source)
```

| State | `applied` | Startup log | Listing |
|---|---|---|---|
| No row, or `settings` NULL | false | "no sync is recorded" warning | `settings_applied: false`, `last_sync: null` (or the old sync if a row exists without settings) |
| Row, `settings` differs | false | "changed since its last sync at T" warning | `settings_applied: false`, `last_sync` as today |
| Row, `settings` equal | true | nothing | `settings_applied: true` |

Transitions: only a successful sync moves a source to applied (it saves the current
fingerprint). A configuration change plus restart, an `INDEXING_VERSION` bump, or an
index rebuild moves it to not applied. A failed sync changes nothing (spec 006 FR-002).

## SourceInfo (API model, `GET /v1/sources`)

Gains one field:

| Field | Type | Notes |
|---|---|---|
| `settings_applied` | `bool` | Always present. Never the fingerprint itself (FR-005). |
