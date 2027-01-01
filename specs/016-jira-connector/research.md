# Research: Jira Connector with Permission Mirroring

**Feature**: [spec.md](spec.md) · **Date**: 2026-12-31

All endpoints are Jira Cloud platform REST API **v3**, relative to the site URL
(`https://<site>.atlassian.net`). Reference:
<https://developer.atlassian.com/cloud/jira/platform/rest/v3/intro/>.

## R1. Deployment and authentication

- **Decision**: Jira Cloud only. HTTP Basic auth with the account's email address and an
  API token (`Authorization: Basic base64(email:token)`). The token is read from the
  environment variable named in `auth.secret_ref`; the email is `auth.email`.
- **Rationale**: Clarification Q1. API tokens are the documented way for scripts to call
  Jira Cloud ([basic auth for REST APIs](https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/)).
  OAuth 2.0 (3LO) needs an app registration and a user consent flow, which does not fit
  a server-side sync account.
- **Alternatives**: OAuth 2.0 3LO (later, if a hosted OpenRAG needs it); Data Center
  personal access tokens (Data Center is a later ticket).
- **Start-of-sync checks** (before anything is written, FR-012/FR-017):
  - `GET /rest/api/3/myself` → 401/403 means bad credentials; also gives the account's
    `timeZone`, needed for JQL dates (R4).
    [Myself](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-myself/)
  - `GET /rest/api/3/mypermissions?permissions=ADMINISTER,BROWSE_PROJECTS&projectKey=<KEY>`
    per configured project: the account needs `BROWSE_PROJECTS` on each project and the
    global `ADMINISTER` permission (R3).
    [Permissions](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-permissions/)
  - `GET /rest/api/3/project/<KEY>` → 404 means unknown or invisible project; the
    `style` field (`classic` vs `next-gen`) decides support (R8).
    [Projects](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-projects/)

## R2. Reading issues and comments

- **Decision**: Enhanced JQL search, `GET /rest/api/3/search/jql`
  ([Issue search](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/)),
  paged with `nextPageToken` (no `startAt`, no total; pages are sequential), with
  explicit `fields=summary,description,issuetype,status,priority,labels,components,reporter,assignee,created,updated,security,issuelinks,parent,subtasks,attachment,comment,project`
  plus any user/group custom fields the permission scheme refers to (R5), and
  `maxResults=100`.
- Comments: the `comment` field embedded in search results holds only the first page.
  When its `total` exceeds the returned count, read the rest with
  `GET /rest/api/3/issue/{issueIdOrKey}/comment?startAt=&maxResults=100`
  ([Issue comments](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-comments/)).
  Each comment carries `visibility` (`{type: "group"|"role", value, identifier}`) when
  restricted.
- Rich text: v3 returns `description` and comment `body` as Atlassian Document Format
  (ADF) JSON ([ADF structure](https://developer.atlassian.com/cloud/jira/platform/apis/document/structure/)).
  A small in-house converter turns ADF into plain text (paragraphs, headings, lists,
  code blocks, tables as rows, mentions as display names, links as text plus URL).
  Unknown node types contribute their text children; nothing raises.
- **Rationale**: `/rest/api/3/search` (startAt paging) is deprecated in favour of
  `/search/jql`. No third-party Jira library: `httpx` is already a dependency, the
  surface is small, and `httpx.MockTransport` gives a faithful fake for tests.
- **Alternatives**: `atlassian-python-api` / `jira` packages (extra dependency, sync
  I/O, harder to fake at the HTTP level); `expand=renderedFields` HTML (needs an HTML
  parser and loses structure).

## R3. Project browse permissions

- **Decision**: Resolve "who can browse" from the project's permission scheme:
  - `GET /rest/api/3/project/{projectKeyOrId}/permissionscheme` → scheme id
    ([Project permission schemes](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-project-permission-schemes/)).
  - `GET /rest/api/3/permissionscheme/{schemeId}/permission?expand=user,group,projectRole,field`
    → grants; keep those with `permission == "BROWSE_PROJECTS"`
    ([Permission schemes](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-permission-schemes/)).
  - Project roles named by grants: `GET /rest/api/3/project/{projectIdOrKey}/role/{id}`
    → `actors[]` (`atlassian-user-role-actor` with `actorUser.accountId`,
    `atlassian-group-role-actor` with `actorGroup.name`)
    ([Project roles](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-project-roles/)).
- **Holder types** and how each becomes access terms (data-model.md AccessTerm):

  | Holder `type` | Meaning | Access term |
  |---|---|---|
  | `anyone` | anonymous access | `ANYONE` → public |
  | `applicationRole` with no `parameter` | any logged-in user | `LOGGED_IN` → the configured `logged_in_group`; unresolved if unset (FR-010a) |
  | `applicationRole` with a `parameter` (one product) | users of that product | **unresolved** (fail closed; reported) |
  | `group` | group (`parameter` = name, `value` = id) | `group:<name>` |
  | `user` | one user (`parameter` = accountId) | `user:<email>`; dropped if email hidden |
  | `projectRole` | role (`parameter` = role id) | role's actors → `user:`/`group:` terms |
  | `projectLead` | project lead | lead's `user:` term |
  | `reporter`, `assignee` | per issue | that issue's reporter/assignee `user:` term |
  | `userCustomField`, `groupCustomField` | per issue (`parameter` = field id) | values of that field on the issue |
  | anything else (e.g. `sd.customer.portal.only`, `reporterWithCreatePermission`) | — | **unresolved** |

  An unresolved holder in a project's browse grants skips that whole project: one
  skipped entry with the project key as its path and reason `permission_unresolved`
  (the log line names the holder); other projects still sync. An unresolved holder
  that only affects some issues (a security level's members, a custom field of an
  unknown type) skips those issues, each reported by key. Nothing is indexed with a
  guess. Unresolved holders
  can only add people, so dropping them would narrow access; but a narrowed copy would
  hide content from people Jira shows it to while silently looking complete, so the
  spec's fail-closed rule (FR-009) reports them instead. Exception: a hidden-email
  `user:` grant is dropped and counted (FR-010b), as clarified.
- **Required permission**: reading permission schemes and role actors needs
  *Administer Jira* (or *Administer projects* per project); security level members
  (R4) need *Administer Jira*. The sync account therefore needs the global
  `ADMINISTER` permission; the start-of-sync check (R1) fails with a message naming it.
- **Rationale**: Mirrors Jira's own model exactly for company-managed projects with one
  call per project plus one per role, instead of one call per issue.
- **Alternatives**: `GET /rest/api/3/user/permission/search?permissions=BROWSE_PROJECTS&issueKey=`
  per issue ([User search](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-user-search/))
  is exact but costs one or more calls per issue (10k+ calls for a 10k-issue project,
  SC-006), returns users only (every group grant becomes a user list), and cannot
  detect membership changes without re-querying every issue.

## R4. Issue security levels and the "both must hold" rule

- **Decision**:
  - The issue's level is in the `security` field (`{id, name}`) of search results.
  - Levels and members: `GET /rest/api/3/project/{projectKeyOrId}/issuesecuritylevelscheme`
    → scheme; `GET /rest/api/3/issuesecurityschemes/level/member?schemeId=<id>&levelId=<id>`
    (paged) → members with the same holder shapes as R3
    ([Issue security schemes](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-security-schemes/),
    [project scheme](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-project-permission-schemes/)).
    The member endpoint is marked experimental and covers company-managed projects only.
  - Jira shows an issue with a level to users who can browse the project **and** match
    the level. OpenRAG's ACL is an OR of `public`, users and groups (ADR 0002), which
    cannot express AND. The connector computes the intersection itself
    (data-model.md, *Intersection rule*): identical terms are kept; `ANYONE` and
    `LOGGED_IN` are neutral for intersection with named users and groups (every named
    Jira user is a logged-in user); a user against a group is kept only if the user is
    a member; two different groups become their common members as users. Group
    members come from `GET /rest/api/3/group/member?groupId=&includeInactiveUsers=false`
    ([Groups](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-groups/)),
    cached for the sync.
  - Restricted comments use the same rule: comment access = issue access ∩ comment
    visibility (group, or role resolved via R3).
- **Rationale**: Exact, fail-closed, no change to the store schema or the shared ACL
  filter (Principle II: retrieval semantics unchanged). Expanded group memberships are
  part of the permission fingerprint (R6), so membership changes are picked up.
- **Alternatives**: Add an "all of" clause to the ACL and the store `WHERE` (schema
  change for every store; ADR-level and out of scope); store only the level's terms
  (leaks to level members without project access).

## R5. Identity matching

- **Decision**: Users match by email address, groups by group name, unchanged
  (clarification Q2). Account IDs from grants, role actors, reporter/assignee and
  user custom fields are turned into emails with
  `GET /rest/api/3/user/bulk?accountId=...` (up to 200 per call)
  ([Users](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-users/)),
  cached per sync. An empty or missing `emailAddress` (profile visibility) drops that
  user term and increments a counter written to the sync log (one line per sync).
  Emails are compared lower-cased; group names exactly (as ADR 0008 does for names).
- `GET /rest/api/3/user/email` is restricted to Connect/Forge apps and is not used.
- **Rationale**: Readable identities that match what the dev headers (and later SSO,
  #4) carry; hiding narrows access only.
- **Alternatives**: account IDs (opaque for callers), configurable mapping (overlaps #4).

## R6. Incremental sync and the cursor

- **Decision**: Cursor format
  `"<max-updated ISO-8601 UTC>|perm=<sha256 hex>|exp=<base64url JSON list of group ids>"`.
  - Query: `project in (<keys>) AND updated >= "<cursor − 5 min>" ORDER BY updated ASC, key ASC`.
    JQL dates have minute precision and are read in the **account's time zone**
    (`/myself.timeZone`), so the cursor instant is converted to that zone and
    formatted `yyyy/MM/dd HH:mm`. The 5-minute overlap absorbs minute rounding and the
    search index's eventual consistency; re-indexing an issue is idempotent (delete +
    upsert in `ingest`).
  - `full=true` (or no cursor) omits the `updated` clause.
  - Permission fingerprint: SHA-256 over a canonical JSON of, per project, the
    browse grants, role actors, security levels and their members, `logged_in_group`,
    and the current members of every group in the **expanded-group set** `E`.
    `E` is the set of groups whose members were materialised into users by the
    intersection rule (R4), including for restricted comments, which are only seen
    during the fetch. The cursor carries `E` (`exp=`), so the next sync can re-check
    exactly those memberships at its start: it recomputes the fingerprint over the
    previous `E`; if it differs from the cursor's, the sync ignores the `updated`
    clause and re-indexes the whole source (as ADR 0008 does for files/git access
    changes). At the end, `E` = previous `E` ∪ groups expanded in this sync (an
    incremental sync keeps old entries because older documents still depend on them;
    a full sync resets `E` to what it expanded), and the fingerprint is stored over
    the new `E`. Cost: one paged member call per expanded group per sync.
  - Issue updates include new or edited comments (Jira bumps `updated`).
  - `cursor()` returns the new value only after `fetch()` finished; on failure the API
    keeps the stored cursor (existing behaviour, and #36's store when merged).
- **Known gap**: per-issue grants via reporter/assignee/custom fields change with the
  issue, so they bump `updated` and are covered; group membership changes for groups
  that are only *named* (not expanded) need no re-index, because group membership is
  evaluated at query time.
- **Rationale**: Reuses the existing cursor contract (string per source) and the
  ADR 0008 pattern; no new storage.
- **Alternatives**: Jira webhooks (needs a public endpoint; later); per-project
  cursors (the cursor is one string per source; a permission change re-indexes the
  whole source, acceptable for a rare event).

## R7. Rate limits and errors

- **Decision**: One shared `httpx.AsyncClient` per sync (timeout 30 s). Retry 429 and
  5xx and transport errors up to 5 attempts, sleeping `Retry-After` seconds when given,
  else `min(1 * 2**attempt, 30)` with jitter
  ([rate limiting](https://developer.atlassian.com/cloud/jira/platform/rate-limiting/)).
  Sequential paging (no concurrency) keeps a first sync of 10k issues (100 pages plus
  comment pages and user lookups) inside Jira's limits (SC-006).
- Whole-source problems raise `SourceUnavailable` (409 / exit 1) with a reason:
  unreachable site, 401/403 on `/myself`, missing `ADMINISTER`/`BROWSE_PROJECTS`,
  unknown project, team-managed project, unset token variable, retries exhausted.
  All except "retries exhausted" are detected before the first document is yielded.
  Retries exhausted mid-sync also raises `SourceUnavailable`; documents already written
  are complete and correctly permissioned, and the cursor is not advanced, so the next
  sync redoes the range (FR-015). The connector guide's "before yielding" rule is about
  configuration problems; the guide gets a sentence on mid-sync failures.
- `SourceUnavailable.path` is a `Path`; for remote sources the URL is passed as a
  string. `Path("https://x")` mangles `//`, so the error is widened to keep a `str`
  location unchanged (`path: Path | str`, stored as given). Small, backwards-compatible.
- Secrets: the token is only placed in the `Authorization` header; error messages name
  the environment variable, never its value; `httpx` request logging is not enabled.

## R8. Project styles

- **Decision**: Company-managed (`style: classic`) projects only. A team-managed
  (`style: next-gen`) project in `projects` fails the sync with
  `SourceUnavailable` naming the project ("team-managed projects are not supported
  yet"), because their access settings (open / limited / private plus roles) are not
  exposed through the permission and security-level APIs above.
- **Rationale**: Fail closed (Principle I); honest scope (Principle V).
- **Follow-up**: a new issue for team-managed projects.

## R9. Documents, ids and chunking

- **Decision**:
  - One `Document` per issue: id `<source>:<issue id>` (numeric id, stable when an
    issue is moved and its key changes), title `<KEY>: <summary>`, url
    `<site>/browse/<KEY>`, `source=SourceType.JIRA`, `updated_at` = issue `updated`.
    Content: a header block of fields (FR-004), the description, then each comment
    with the issue's visibility as `Comment by <name> on <date>:` + text.
  - One `Document` per comment whose access is narrower than the issue's: id
    `<source>:<issue id>#comment-<comment id>`, title `<KEY> comment <id>`, url
    `<site>/browse/<KEY>?focusedCommentId=<id>`, metadata `issue_key`, `issue_id`.
  - Metadata: `key`, `project`, `type`, `status`, `priority`, `labels`, `components`,
    `reporter`, `assignee`, `links` (`[{type, direction, key}]`), `parent`, `subtasks`,
    `attachments` (file names only).
  - Chunking uses the existing `TextChunker`; ticket-thread chunking (README) is a
    later improvement.
- **Withdrawals (FR-009a)**: when an issue (or restricted comment) is skipped as
  unresolved or resolves to no one, the connector yields a *withdrawal* document with
  the same id, empty content and an ACL allowing no one. `ingest()` deletes the old
  chunks and writes none (the chunker produces no chunks for empty content; a test
  pins this).
- **Revised after the security review** (ADR 0013 rule 5): withdrawing by id is not
  enough when Jira stops showing an item to the sync account, because the connector
  can no longer name it. A Jira search does not return an issue under a security level
  that excludes the account, a re-restricted or deleted comment drops out of the
  issue's comment list, and a project the account can no longer browse cannot be
  searched at all. So a document may carry `replaces: DocumentSelector`, applied by
  `ingest()` through `ChunkStore.delete_matching` before the document is written:
  - every issue document (or issue withdrawal) replaces all of that issue's comment
    documents (`jira:<id>#comment-` prefix); the still-restricted ones follow it;
  - a skipped project (unresolved, unreadable, or a security level that excludes the
    account) is withdrawn with one document replacing every document whose metadata
    `project` is its key, instead of paging its issues through search;
  - a level that excludes the account fails the project closed at the start of the
    sync: `load_project` checks every level against the account's own id and groups
    (`/myself?expand=groups`); per-issue holders don't count, since they include the
    account only on some issues.
- **Known limitation** (until #6): deleting an issue, or moving it to a project
  outside the configured ones, leaves its old document indexed with the access it had
  then: those who could see it before still can (as for files today). Earlier drafts
  said lifting a comment restriction only left a narrower copy; that was wrong: if the
  issue was narrowed at the same time, the old comment copy was wider than the issue.
  Every issue document now replaces its comment documents, so it no longer happens.

## R10. Configuration

- **Decision**: Validated at config load, in `SourceConfig`'s after-validator for
  `type: jira` (a `JiraOptions` / `JiraAuth` model, `extra="forbid"`):

  ```yaml
  - type: jira
    name: payments-jira
    options:
      url: https://your-domain.atlassian.net   # https, no path
      projects: [PAY, CORE]                    # one or more project keys
      logged_in_group: staff                   # optional (FR-010a)
    auth:
      type: api_token
      email: openrag-bot@example.com
      secret_ref: JIRA_TOKEN                   # env var holding the API token
  ```

  Errors name the source (`Source 'payments-jira': options.projects: ...`). `access`
  stays rejected. The environment variable's presence is checked at sync time (409),
  not at load, like other runtime secrets.
- **Shared Atlassian pieces for Confluence (#8)**: the HTTP client with retries, the
  Basic-auth settings model, the user/group resolution cache and the ADF converter go
  in `src/openrag/connectors/atlassian/` so Confluence can reuse them. Only what Jira
  needs is built now (Principle V).

## Project-wide decisions → ADR

R3–R5 (how connectors mirror a source's own permission model into the OR-only ACL:
materialising "both must hold" intersections, identity matching by email, fail closed
on unresolved grants) set the pattern Confluence and later connectors follow, so they
are recorded as a new ADR in this PR (constitution, Development Workflow step 3):
**ADR 0013 "Mirror source permission models into ACLs"** (renumber at merge if another
PR takes 0013 first).
