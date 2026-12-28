# Data Model: Configurable, Non-Public-by-Default Access for File and Git Sources

**Feature**: [spec.md](./spec.md) · **Research**: [research.md](./research.md)

No database schema change: chunks already store `acl_public`, `acl_users` and
`acl_groups` (ADR 0002). The changes are in configuration models and the sync cursor.

## AccessConfig (new, configuration)

Who may see a source's content. One per source.

| Field | Type | Default | Rules |
|---|---|---|---|
| `public` | strict boolean | `false` | Only `true`/`false`. `true` = every user. |
| `users` | set of strings | empty | Each name trimmed; empty names rejected; case-sensitive. |
| `groups` | set of strings | empty | Same as `users`. |

- Unknown keys are rejected.
- **Grants someone** = `public` or `users` non-empty or `groups` non-empty.
- Maps one-to-one to the existing `ACL` model (`ACL(public, users, groups)`).

## SourceConfig (changed)

| Field | Change |
|---|---|
| `access` | **New**, `AccessConfig` or absent. |

Validation (model-level, runs whenever a `SourceConfig` is built, including
`load_config()`):

| Source type | `access` absent | `access` grants no one | `access` grants someone |
|---|---|---|---|
| `files`, `git` | ❌ error naming the source | ❌ error naming the source | ✅ |
| any other type | ✅ (permissions come from the source) | ❌ "not supported" | ❌ "not supported" |

## Document / Chunk ACL (unchanged model, new source of values)

For `files` and `git` sources, every `Document.acl` (and so every `Chunk.acl`) equals
`ACL(**access)` of its source. Previously always `ACL(public=True)`.

## Sync cursor for files and git sources (changed format)

| Version | Format | Example |
|---|---|---|
| before | `<mtime>` | `1798368988.6517031` |
| after | `<mtime>\|access=<fingerprint>` | `1798368988.6517031\|access=3f9a1c2b7d10` |

- `fingerprint` = first 12 hex characters of SHA-256 over the canonical access settings
  (`public`, sorted `users`, sorted `groups`).
- **State transition on `fetch(since=cursor)`**:
  - fingerprint matches → incremental: only files with mtime > cursor mtime.
  - fingerprint differs, or cursor has no fingerprint (older format), or no cursor →
    full: every matching file is emitted again with the current ACL.
- The cursor stays opaque to callers (API, pipeline); only the connector parses it.
