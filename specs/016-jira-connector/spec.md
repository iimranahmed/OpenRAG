# Feature Specification: Jira Connector with Permission Mirroring

**Feature Branch**: `016-jira-connector`

**Created**: 2026-12-31

**Status**: Draft

**Input**: User description: "Issue #7 — Jira connector with ACL sync. Index issues, comments and links; mirror project/issue permissions into chunk ACLs; incremental sync. Currently a stub returning 501."

**Tracking**: [#7](https://github.com/iimranahmed/OpenRAG/issues/7) · Constitution Principle I (Permission-Aware by Default) · ADR 0002 (permissions in the store query) · ADR 0009 (skip and report)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Search Jira issues as yourself (Priority: P1)

An operator adds a Jira site and one or more projects as a source. After a sync, people
can find issues (summary, description, key fields and comments) through OpenRAG search
and answers, and every result links back to the issue in Jira. Each person sees only
the issues they could open in Jira.

**Why this priority**: This is the feature. Without it Jira sources return 501. Shipping
search without correct permissions would break the project's non-negotiable principle,
so permissions are part of this story, not a later one.

**Independent Test**: Against a simulated Jira with two projects, one browsable by
group `payments` and one by everyone on the site, sync the source and query as a member
of `payments` and as an outsider. The member finds issues from both; the outsider finds
only the open project's issues, through vector, keyword and hybrid search and in the
passages given to the answer model.

**Acceptance Scenarios**:

1. **Given** a Jira source for project PAY, browsable only by group `payments`,
   **When** it is synced and `alice` (in `payments`) searches for text in PAY-12's
   description, **Then** PAY-12 is returned with its key, title and a link to the issue.
2. **Given** the same source, **When** `bob` (not in `payments`) runs the same search
   or asks a question about PAY-12, **Then** no PAY content is returned or sent to the
   answer model.
3. **Given** an issue with comments, **When** it is synced, **Then** text found only in
   a comment is searchable and the result identifies the issue it belongs to.
4. **Given** an issue that links to other issues (blocks, relates to, epic, parent),
   **When** it is synced, **Then** the linked keys are recorded with the issue and the
   linked issues' text is not copied into it.

---

### User Story 2 - Restricted issues and comments stay restricted (Priority: P1)

Jira lets an issue be narrowed below its project (issue security levels), and a
comment be limited to a project role or group. OpenRAG mirrors both: restricted issues
and comments are visible only to the people Jira allows.

**Why this priority**: These are exactly the items people restrict on purpose
(security incidents, HR or customer data). Mirroring only project-level access would
leak them.

**Independent Test**: In the simulated Jira, put PAY-7 under a security level allowing
only group `security`, and add a comment on PAY-12 restricted to role `Developers`.
Query as members and non-members of each.

**Acceptance Scenarios**:

1. **Given** PAY-7 has a security level allowing only group `security`, **When**
   `alice` (in `payments` but not `security`) searches for PAY-7's text, **Then** it is
   not returned; `carol` (in `security`) finds it.
2. **Given** a comment on PAY-12 restricted to role `Developers`, **When** a user who
   can see PAY-12 but is not in that role searches for the comment's text, **Then** the
   comment is not returned, while the rest of PAY-12 is.
3. **Given** a permission grant that OpenRAG cannot resolve to concrete users or
   groups, **When** the source is synced, **Then** the affected issues or comments are
   not indexed and the sync result lists them with a reason; nothing is indexed with
   wider access than Jira gives.

---

### User Story 3 - Keep the index current without re-reading everything (Priority: P2)

After the first sync, later syncs fetch only issues created or changed since the last
one, and permission changes in Jira reach the index.

**Why this priority**: Jira sites hold tens of thousands of issues; re-reading and
re-embedding all of them on every sync is slow and costs API calls. Correctness of
permissions over time matters as much as freshness of text.

**Independent Test**: Sync, edit one issue and add a comment to another in the
simulated Jira, sync again, and check that only those two issues are re-indexed. Then
change the project's permission grants and sync again: the whole project is re-indexed
with the new access.

**Acceptance Scenarios**:

1. **Given** a synced source, **When** one issue is edited and the source is synced
   again, **Then** only that issue is fetched and re-indexed, and search shows the new
   text.
2. **Given** a synced source, **When** the project's browse permissions or an issue
   security level's members change and the source is synced, **Then** every affected
   issue's access is updated, even if the issues themselves did not change.
3. **Given** a sync request with `full=true`, **When** it runs, **Then** every issue in
   scope is fetched again regardless of the last sync position.
4. **Given** a sync that fails part-way, **When** the next sync runs, **Then** it
   resumes from the last successful position, so no change is missed.

---

### User Story 4 - Clear errors when the source is misconfigured (Priority: P3)

When the Jira URL, credentials or project keys are wrong, or the account OpenRAG uses
cannot read permissions, the operator gets an error naming the source and what to fix,
and nothing is indexed.

**Why this priority**: Saves setup time; mirrors how files/git sources already behave
(409 naming the source).

**Independent Test**: Configure a bad token, an unreachable URL and an unknown project
key in turn; each sync fails with a message naming the source and the problem, and the
index is unchanged.

**Acceptance Scenarios**:

1. **Given** an invalid token, **When** the source is synced, **Then** the sync fails
   with an error naming the source and saying authentication failed, and no documents
   are written.
2. **Given** a project key the account cannot see or that does not exist, **When** the
   source is synced, **Then** the error names the project.
3. **Given** an account that can read issues but not the project's permission
   settings, **When** the source is synced, **Then** the sync fails closed with an
   error saying which permission the account needs, instead of guessing access.

---

### Edge Cases

- **Grants to "anyone on the web" (anonymous access)**: the project's issues are
  public at the source, so they are indexed as public.
- **Grants to "any logged-in user" of the Jira site**: mapped to the source's
  configured logged-in group; without that setting the affected issues are not
  indexed and are reported (FR-010a).
- **Per-issue grants** (reporter, assignee, a user or group custom field): resolved
  per issue to the concrete users or groups on that issue.
- **Issue moved to another configured project, or its security level changed**: the
  issue's update makes it reappear in the incremental sync, and its access is
  recomputed, as long as the sync account can still see it.
- **Jira hides an item from the sync account** (this is neither a deletion nor a
  move; security review findings 2–4): an issue put under a security level that
  excludes the account, a comment re-restricted to a group the account is not in, a
  project the account can no longer browse. Jira's search no longer returns them, so
  they cannot be re-indexed one by one. A project with any level that excludes the
  account is skipped and reported (naming the level) and everything indexed from it is
  withdrawn; a project the account can't browse is skipped as `unreadable` and
  withdrawn the same way, while the other projects still sync; re-indexing an issue
  removes every comment document it no longer lists (ADR 0013 rule 5).
- **Issue deleted in Jira, or moved out of the configured projects**: removal from
  the index depends on deletion handling (#6); until then it stays searchable under its
  last known access. Documented as a known limitation.
- **Deactivated Jira accounts**: get no access through any individual grant (role
  actor, user grant, project lead, reporter, assignee, user field); deactivating a
  project-level account forces a full re-index.
- **Rate limiting (HTTP 429) or temporary server errors**: retried with back-off; if
  retries run out, the sync fails as a whole and the stored position is not advanced.
- **Very large descriptions or comment threads**: indexed in full through the normal
  chunking; nothing is silently truncated.
- **Attachments**: not indexed (PDF and Office parsing is #9); their names are
  recorded as metadata only.
- **Rich-text fields** (Atlassian document format or wiki markup): converted to plain
  text; formatting that cannot be converted is dropped, not the text.
- **A user whose email Jira does not reveal** (privacy settings): a grant to that
  user individually is dropped and reported; the user can still see content through
  groups. Dropping a grant only narrows access, so it never leaks.
- **Empty project**: a successful sync with zero documents, not an error.

## Clarifications

### Session 2026-12-31

- Q: Which Jira deployment(s) are in scope? → A: Jira Cloud only (site URL plus an
  account email and API token). Jira Data Center / Server is a later ticket.
- Q: How are Jira people and groups matched to OpenRAG identities? → A: Users by email
  address, groups by Jira group name as-is. Users whose email Jira does not reveal get
  access only through their groups, never individually.
- Q: What do "any logged-in user" grants map to? → A: A group named in the source's
  configuration (e.g. `logged_in_group: staff`). Without that setting, projects (or
  issues) relying on such a grant fail closed: they are not indexed and are reported.

## Requirements *(mandatory)*

### Functional Requirements

**Configuration and scope**

- **FR-001**: An operator MUST be able to configure a Jira Cloud source with the site URL,
  the project keys to index, and credentials taken from an environment variable or
  secret reference (never written in the config file itself).
- **FR-002**: The configuration MUST be validated at load time: missing URL, empty
  project list or missing credentials reference are errors naming the source. The
  `access` setting MUST remain rejected for Jira sources (access comes from Jira).
- **FR-003**: Credentials MUST NOT appear in logs, error messages, sync results or
  stored documents.

**Content**

- **FR-004**: Each issue MUST be indexed with its key, summary, description, type,
  status, priority, labels, components, reporter, assignee, created/updated dates and
  a link to the issue in Jira.
- **FR-005**: Comments MUST be indexed and attributed to their issue. A comment whose
  visibility is the same as its issue's MAY be indexed with the issue; a comment with
  narrower visibility MUST be indexed separately with its own, narrower access, never
  merged into content with wider access.
- **FR-006**: Issue links, parent/epic and sub-task relationships MUST be recorded as
  metadata (the related issue keys and link types) without copying the related issues'
  text.
- **FR-007**: Rich-text content MUST be converted to readable plain text.

**Permissions (security-critical)**

- **FR-008**: Each indexed issue MUST carry access equal to the set of people who can
  browse it in Jira: the project's browse grants (users, groups, project roles resolved
  to their users and groups, and per-issue grants such as reporter or assignee),
  narrowed by the issue's security level when it has one.
- **FR-009**: Nothing MUST be indexed with wider access than Jira gives. When a grant
  cannot be resolved to concrete users or groups (unknown grant type, role members not
  readable, identity not revealed), the affected item MUST be excluded and reported in
  the sync result with a reason; when the problem affects a whole project, that
  project MUST be skipped and reported while other projects still sync. The connector
  MUST NOT fall back to public.
- **FR-009a**: When an issue or restricted comment that may have been indexed before is
  now excluded (its permissions can no longer be resolved, its project is skipped, or
  no one can see it any more), a sync that reaches it MUST remove the earlier copy from
  the index, so no stale copy keeps wider access than Jira now gives.
- **FR-010**: Issues MUST be indexed as public only when Jira grants anonymous
  ("anyone") browse access to them.
- **FR-010a**: A grant to "any logged-in user" of the Jira site MUST be mapped to the
  group named by the source's `logged_in_group` setting. If the setting is absent,
  issues whose access depends on such a grant MUST NOT be indexed and MUST be reported
  with a reason telling the operator to set it.
- **FR-010b**: Jira users MUST be matched to OpenRAG users by email address, and Jira
  groups to OpenRAG groups by group name, unchanged. A user grant whose email Jira does
  not reveal MUST be dropped (narrowing access) and logged with a per-sync count of
  dropped users; it MUST NOT cause wider access.
- **FR-011**: A sync MUST detect changes to the permissions that determine access
  (project browse grants, role membership, security level members, and group
  membership where it is mirrored) and re-apply access to every affected issue, even
  when the issues themselves are unchanged.
- **FR-012**: The account OpenRAG uses MUST be checked, before any document is written,
  for the permissions needed to read issues and permission settings; if it lacks them,
  the sync MUST fail with an error saying which permission is missing.

**Sync behaviour**

- **FR-013**: A sync MUST be incremental by default: only issues created or updated
  since the last successful sync position are fetched (comments added or edited count
  as updates of their issue).
- **FR-014**: A sync with `full=true` MUST ignore the stored position and fetch every
  issue in scope.
- **FR-015**: A failed sync MUST NOT advance the stored position, so the next sync
  repeats the missed range; re-indexing an issue twice MUST be harmless.
- **FR-016**: Temporary failures (rate limiting, timeouts, server errors) MUST be
  retried with back-off, honouring the server's retry hint when given, up to a bounded
  number of attempts.
- **FR-017**: Problems with the source as a whole (unreachable site, failed
  authentication, unknown project, missing permissions) MUST be detected at the start
  of the sync and fail it before any document is written, with an error naming the
  source and what to fix (409 from the API, exit status 1 from the CLI), as for other
  connectors. If Jira stops responding part-way through (retries exhausted, FR-016),
  the sync fails with the same kind of error; documents already written stay (each is
  complete and carries correct access) and the stored position is not advanced
  (FR-015).
- **FR-018**: Single items that cannot be indexed (e.g. permissions unresolved for one
  issue, content that cannot be read) MUST be skipped and listed in the sync result
  with the issue key and a reason, without failing the sync.

**Testing**

- **FR-019**: All tests MUST run without a real Jira, using a simulated Jira that
  reproduces its permission model, paging and error responses. Tests MUST prove,
  through vector, keyword and hybrid search and the answer pipeline, that restricted
  issues and restricted comments never reach users Jira would not show them to.

### Key Entities

- **Jira source**: a configured site URL, set of project keys, credentials reference,
  and sync position. One source can span several projects.
- **Issue document**: one indexed unit per issue (fields, description, comments with
  the same visibility), with the issue key as its stable identity, a link back to
  Jira, relationship metadata and an access rule.
- **Restricted comment document**: a comment whose visibility is narrower than its
  issue's, indexed on its own with the narrower access and a reference to its issue.
- **Access rule**: the public flag, users and groups computed from the project's
  browse grants, roles, per-issue grants and security level (maps onto the existing
  ACL).
- **Permission fingerprint**: a summary of the permission settings that determine
  access in each project; a change triggers re-applying access to that project's
  issues.
- **Sync position**: the last successfully synced update time plus the permission
  fingerprint, stored like other sources' cursors.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In the permission test suite, 0 restricted issues or comments are
  returned to, or sent to the answer model for, users Jira would not show them to,
  across all retrieval modes.
- **SC-002**: After a first sync, a sync where 1% of issues changed re-fetches at most
  those issues (plus any whose access changed), not the whole source.
- **SC-003**: A permission change in Jira is reflected in search results after the
  next sync, in 100% of the test scenarios (grant removed, user removed from a role,
  security level narrowed).
- **SC-004**: Each misconfiguration in User Story 4 produces an error that names the
  source and the specific problem, with no documents written.
- **SC-005**: An operator can go from adding a Jira source to the config to searching
  its issues by following the README in under 10 minutes (excluding first-sync time).
- **SC-006**: A first sync of a 10,000-issue project completes without exceeding Jira's
  rate limits (no failed sync due to unhandled 429 responses).

## Assumptions

- The sync-position store from #5 / PR #36 is used if merged first; otherwise the
  connector uses the existing cursor mechanism, which this spec does not change.
- Deletions and issues moved out of scope are handled by #6; this spec only notes the
  limitation.
- Confluence (#8) will follow and should reuse this feature's Atlassian site
  connection, authentication and identity/group resolution. Building them as shared
  pieces is a design goal; Confluence itself is out of scope.
- Identity in OpenRAG still comes from the dev headers until #4 (real authentication);
  callers send their email address as the user and their Jira group names as groups.
- Only Jira Cloud is supported; Data Center / Server is a later ticket.
- Group membership is resolved at query time from the caller's identity, so OpenRAG
  stores Jira group names on documents rather than expanding groups into users; role
  members that are groups are stored as groups.
- Attachments, work logs, change history and custom fields beyond those in FR-004 are
  out of scope for this feature.
- Scheduled syncs (the `sync.schedule` setting in examples) are not part of this
  feature; syncs are triggered through the existing API and CLI.
- Links between issues are stored as metadata; turning them into a knowledge graph is a
  later feature.
