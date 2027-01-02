# Contract: syncing a Jira source

`POST /v1/sources/{name}/sync[?full=true]`, as for
every source. Jira sources stop returning 501.

## Success (200)

```json
{
  "source": "payments-jira",
  "documents": 1203,
  "chunks": 4410,
  "cursor": "2026-12-31T09:14:02Z|perm=3f9c…|exp=WyIxMjMiXQ",
  "skipped_count": 2,
  "skipped": [
    {"path": "OPS", "reason": "permission_unresolved"},
    {"path": "PAY-77 comment 10071", "reason": "permission_unresolved"}
  ]
}
```

- `documents` counts issue documents, restricted-comment documents and withdrawals
  ([data-model.md](../data-model.md) Withdrawal) processed.
- `reason` gains `permission_unresolved` (additive change to spec 002's contract; the
  other reasons are unchanged). Paths for Jira are a project key, an issue key, or
  `<issue key> comment <id>` ([data-model.md](../data-model.md) SkippedItem).
- A configured project that does not exist or that the account cannot browse is
  reported as `{"path": "<key>", "reason": "unreadable"}`; the other projects still
  sync, and every document indexed from it earlier is withdrawn (security review,
  finding 4). A project whose grants or security levels can't be mirrored is reported
  as `permission_unresolved` and withdrawn the same way.
- `cursor` format: [data-model.md](../data-model.md) Cursor. Clients treat it as opaque.

## Whole-source errors (409 `SourceUnavailable`)

(The CLI has no command that syncs a configured source yet, so there is no CLI
exit status to specify here.)

Detected before any document is written, except the last row. The stored cursor is
unchanged in every case.

| Situation | `detail` (after `Source 'payments-jira': <location> `) |
|---|---|
| token variable unset or empty | `environment variable JIRA_TOKEN is not set (the Jira API token)` |
| site unreachable / DNS / TLS | `is not reachable: <error class>` |
| 401/403 from `/myself` | `rejected the credentials for openrag-bot@example.com: check auth.email and the API token` |
| missing global `ADMINISTER` | `the account needs the "Administer Jira" global permission to read permission schemes and issue security levels` |
| team-managed project | `project PAY is team-managed; only company-managed projects are supported yet` |
| retries exhausted mid-sync | `stopped responding after 5 attempts (<status>); documents synced so far are kept and the next sync resumes from the last cursor` |

The location is the site URL. The token value never appears.

## Log

- One WARNING per skipped item: `source <name>: skipped <path> (permission_unresolved: <holder type>[ <parameter>])`.
- One INFO line per sync when user grants were dropped for hidden emails:
  `source <name>: <n> user grants dropped (email not visible); those users keep access through groups`.
- Retries: one WARNING per retried request with status and wait time.
