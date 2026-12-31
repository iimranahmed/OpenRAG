# Data Model: Jira Connector with Permission Mirroring

**Feature**: [spec.md](spec.md) · **Research**: [research.md](research.md)

No store schema changes. Jira content becomes ordinary `Document`s with an `ACL`
(ADR 0002); everything below lives in the connector during a sync, except the cursor.

## JiraOptions (config, `SourceConfig.options` for `type: jira`)

| Field | Type | Rules |
|---|---|---|
| `url` | string | Required. `https://` scheme, host only (no path, query or fragment); trailing `/` stripped. |
| `projects` | list of strings | Required, at least one. Each a Jira project key: `^[A-Z][A-Z0-9_]+$`. Duplicates are an error. |
| `logged_in_group` | string or absent | Optional. Non-empty after trimming. The OpenRAG group that "any logged-in user" grants map to (FR-010a). |

Unknown keys are errors (`extra="forbid"`).

## JiraAuth (config, `SourceConfig.auth` for `type: jira`)

| Field | Type | Rules |
|---|---|---|
| `type` | `"api_token"` | Required; the only supported value. |
| `email` | string | Required; contains `@`. The sync account's login email. |
| `secret_ref` | string | Required; an environment variable name (`^[A-Za-z_][A-Za-z0-9_]*$`). Its value (the API token) is read at sync time; unset or empty → `SourceUnavailable`. Never logged. |

Validation errors are raised from `SourceConfig`'s after-validator and carry the source
name (existing `_name_the_source_in_errors` wrapper). `access` remains rejected for Jira.

## AccessTerm

One way of being allowed to see something, after resolution:

| Kind | Value | Maps to ACL |
|---|---|---|
| `ANYONE` | — | `public = True` |
| `LOGGED_IN` | — | `groups ∋ logged_in_group` (only exists when the setting is present) |
| `USER` | email, lower-cased | `users ∋ email` |
| `GROUP` | Jira group name, as-is | `groups ∋ name` |

An **AccessSet** is a set of AccessTerms meaning "any of these". Unresolvable holders
never become terms: they mark the set (or the affected issue) *unresolved*
(research R3).

## Holder resolution (research R3 table)

`resolve(holder, project, issue) → set[AccessTerm] | UNRESOLVED`

- `projectRole` → union of its actors (users → `USER`, groups → `GROUP`).
- `reporter` / `assignee` / `projectLead` / `userCustomField` → that issue's user(s),
  or the project lead, as `USER` terms; no user on the issue → empty set.
- `groupCustomField` → that issue's group value(s) as `GROUP` terms.
- `user` → `USER`; a user with no visible email → empty set + hidden-email counter.
- `applicationRole` without `parameter` → `{LOGGED_IN}` if `logged_in_group` is set,
  else UNRESOLVED.
- Any other holder type, or `applicationRole` with a `parameter` → UNRESOLVED.

## Intersection rule (both must hold)

`intersect(A, B)` for two AccessSets (project browse ∩ security level; issue access ∩
comment visibility):

1. If `ANYONE ∈ A`, the result is `B` (and vice versa). If both, `{ANYONE}`.
2. If `LOGGED_IN ∈ A`, the result is `B` without `ANYONE` (every named user and group
   member is a logged-in user); if `B` also has only `ANYONE`/`LOGGED_IN`, the
   result is `{LOGGED_IN}`. Symmetric.
3. Otherwise, for named terms:
   - a term in both sets is kept;
   - `USER u ∈ A` and `GROUP g ∈ B` (or the reverse): keep `USER u` if `u` is a member
     of `g`;
   - `GROUP g ∈ A` and `GROUP h ∈ B`, `g ≠ h`: add `USER u` for every `u` that is a
     member of both.
4. Group members are fetched once per group per sync and their emails resolved
   (hidden emails dropped). Every group expanded here is recorded in the
   PermissionFingerprint.

Result is always a subset of what both sides allow. Property tests check
`allowed(intersect(A,B), p) ⇒ allowed(A,p) ∧ allowed(B,p)` for generated sets and
principals.

## IssueAccess

`IssueAccess = intersect(projectBrowse(issue), levelMembers(issue.security))` when the
issue has a security level, else `projectBrowse(issue)`, where per-issue holders are
resolved against the issue. UNRESOLVED anywhere in the inputs → the issue is skipped
(`permission_unresolved`). An empty resulting set (no one can see it) → the issue is
not indexed and not reported (nothing to show; matches Jira).

ACL conversion: `ACL(public=ANYONE∈S, users={USER values}, groups={GROUP values} ∪
({logged_in_group} if LOGGED_IN∈S))`.

## Document shapes (research R9)

### Issue document

| Field | Value |
|---|---|
| `id` | `<source name>:<issue id>` |
| `source` | `SourceType.JIRA` |
| `source_name` | source name |
| `title` | `<KEY>: <summary>` |
| `url` | `<url>/browse/<KEY>` |
| `content` | field header (key, type, status, priority, labels, components, reporter, assignee, created, updated), description text, then comments that share the issue's access |
| `metadata` | `key`, `project`, `type`, `status`, `priority`, `labels`, `components`, `reporter`, `assignee`, `links` (`[{type, direction, key}]`), `parent`, `subtasks`, `attachments` (names) |
| `acl` | IssueAccess as ACL |
| `updated_at` | issue `updated` |

### Restricted comment document

Created when `CommentAccess = intersect(IssueAccess, visibility)` differs from
IssueAccess (a comment with no `visibility` shares the issue's access).

| Field | Value |
|---|---|
| `id` | `<source name>:<issue id>#comment-<comment id>` |
| `title` | `<KEY> comment <comment id>` |
| `url` | `<url>/browse/<KEY>?focusedCommentId=<comment id>` |
| `content` | `Comment by <author> on <date>:` + text |
| `metadata` | `issue_key`, `issue_id`, `visibility` (`{type, value}`) |
| `acl` | CommentAccess as ACL; an empty CommentAccess → not indexed |

A comment whose visibility role or group cannot be resolved → that comment is skipped
and reported (`<KEY> comment <id>`, `permission_unresolved`); the issue is still
indexed without it.

## SkippedItem (sync result)

Reuses `SkippedFile` (`path`, `reason`); the `reason` literal gains one value:

| reason | path | When |
|---|---|---|
| `permission_unresolved` | `PAY` (a project key) | a browse grant of the project cannot be resolved; the whole project is skipped |
| `permission_unresolved` | `PAY-12` | the issue's security level or a per-issue holder cannot be resolved |
| `permission_unresolved` | `PAY-12 comment 10071` | a restricted comment's visibility cannot be resolved |
| `unreadable` | `PAY-12` | the issue's content could not be read or converted |

The sync result lists at most 50 entries; `skipped_count` is the total (spec 002).

## PermissionFingerprint

SHA-256 (hex) of canonical JSON (sorted keys, sorted lists) of, for each configured
project in key order: browse grants (holder type + parameter), resolved role actors,
security levels with their member holders, the member emails of every group expanded
by the intersection rule, the `logged_in_group` setting, and the set of project keys.
Per-issue values (reporter, assignee, custom fields) are excluded: they change with the
issue and bump `updated`.

## Cursor

`"<ISO-8601 UTC instant of the greatest issue updated seen>|perm=<fingerprint>"`.

- Parsed leniently: anything unparseable → treated as no cursor (full sync).
- Fingerprint differs from the freshly computed one → full sync.
- Empty source → `"|perm=<fingerprint>"` with no instant; next sync is full but cheap.
- Returned by `cursor()` only after `fetch()` completes; otherwise `None`.
