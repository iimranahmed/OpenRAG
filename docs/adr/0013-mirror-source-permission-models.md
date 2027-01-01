# 0013. Mirror a source's own permission model into ACLs, failing closed

- **Status:** Accepted
- **Date:** 2027-01-01
- **Related:** [#7](https://github.com/iimranahmed/OpenRAG/issues/7), [spec 016](../../specs/016-jira-connector/spec.md) ([research](../../specs/016-jira-connector/research.md) R3–R6), [ADR 0002](0002-enforce-permissions-in-the-store-query.md), [ADR 0008](0008-per-source-access-settings.md)

## Context

ADR 0002 enforces each chunk's ACL in the store query; the ACL is "any of": public,
a set of users, a set of groups. Sources such as Jira (and later Confluence) have a
permission model of their own, richer than that:

- access is granted to users, groups, project roles, "any logged-in user", anonymous
  users and per-item holders (reporter, assignee, user/group fields);
- some rules are "both must hold": an issue under a security level is visible only to
  people who can browse the project **and** match the level; a comment restricted to a
  role or group is visible only to people who can see the issue **and** are in it;
- the people behind a grant are identified by account ids, and the site may hide their
  email addresses.

Connectors need one consistent way to turn that into OpenRAG ACLs without ever
granting more than the source does (constitution Principle I).

## Decision

For sources with their own permission model, the connector computes each document's
ACL itself:

1. **Identity**: users are matched to OpenRAG users by email address (lower-cased);
   groups by the source's group name, unchanged. A user whose email is not visible
   gets no individual entry (access only through groups); this only narrows access.
   A deactivated account gets no entry at all, as in the source.
2. **Fail closed**: a grant that cannot be turned into concrete users or groups (an
   unknown holder type, a product-scoped role, "any logged-in user" without a
   configured `logged_in_group`) is never guessed. The affected item (or whole
   project) is skipped and reported (`permission_unresolved`), and any copy indexed
   earlier is **withdrawn**: the connector yields an empty document with the same id,
   which removes its chunks. The same applies when the source would hide items from
   the sync account itself (for Jira, a security level the account is not surely in):
   such items could never be re-read or withdrawn one by one later, so the whole
   project is skipped until the account is added.
3. **Intersections are computed, not approximated**: "both must hold" rules go
   through one function that keeps identical terms, treats anonymous and "logged-in"
   as neutral against named users and groups, keeps a user against a group only if
   they are a member, and turns two different groups into their common members as
   users. A property test checks it against a reference model of the source: never
   more access, and none lost when emails are visible.
4. **Permission changes reach the index**: the sync cursor carries a fingerprint of
   everything that decides access (grants, role members, security level members, the
   members of every group expanded by rule 3, `logged_in_group`) and the list of
   expanded groups; a different fingerprint at the next sync forces a full re-index,
   as ADR 0008 does for configured access.
5. **Withdrawing what can no longer be named**: a connector sometimes cannot list the
   documents it must withdraw, because the source stops showing them to it (a comment
   re-restricted to a group the sync account is not in, a deleted comment, a project
   the account can no longer browse). For that, a document may carry a typed
   `replaces: DocumentSelector` (`source_name`, `id_prefix`, exact `metadata` values).
   `ingest()` first deletes, in every store, all documents the selector matches, then
   writes the document; the connector yields again, after it, those that still exist.
   A Jira issue document replaces `jira:<issue id>#comment-*`, so a comment that
   vanished from the issue's list loses its copy; a skipped project yields one
   withdrawal that replaces every document with `metadata.project = <key>`. This is
   the one store addition: `ChunkStore.delete_matching(selector)`, in every store
   (in-memory keyword and vector, pgvector), matching on the chunk metadata
   `source_name` the chunker already records. `ingest()` refuses a selector naming
   another source than the connector's. It is deliberately minimal and should fold
   into the typed sync contract (what a connector may ask the stores to add, replace
   and delete) requested in the review of #40, when that is written.
6. The store schema and the shared ACL filter are unchanged.

For Jira this needs a sync account with the "Administer Jira" global permission, which
is the only way to read permission schemes and security level members.

## Consequences

- Restricted issues and comments are searchable by exactly the people the source
  shows them to, through every retrieval mode; the only store change is
  `delete_matching` (no schema or filter change).
- Group overlaps become user lists on the affected documents; a membership change in
  those groups costs a full re-index of the source (detected by the fingerprint).
- Content whose permissions can't be mirrored is missing from search, visibly
  (skipped list and log), rather than shown to the wrong people.
- People must be identified by email in OpenRAG (dev headers today, SSO with #4); a
  caller sending a differently-cased email gets less access, never more.
- The sync account is powerful; its token must be handled as a secret (environment
  variable named in config, never logged). It must also be able to see everything it
  indexes (for Jira: a member of every issue security level), or the project is
  skipped.
- Deleted items and items moved out of scope still need deletion handling (#6).

## Alternatives considered

- **Add an "all of" clause to the ACL and every store's filter**: expresses the rules
  directly, but changes the schema and query of every store and ADR 0002; kept for
  later if user lists grow too large.
- **Ask the source per item who may see it** (Jira's permission search per issue):
  exact, but one or more calls per issue, users only, and no way to notice membership
  changes without asking again for every item.
- **Drop unresolvable grants and index with the rest**: narrower than the source, so
  safe, but silently hides content from people who should see it; reporting it was
  preferred (spec 016 FR-009).
- **Map "any logged-in user" to public**: wider than Jira when OpenRAG serves people
  outside the Jira site.
