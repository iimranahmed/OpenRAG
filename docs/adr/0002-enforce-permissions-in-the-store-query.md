# 0002. Enforce permissions inside the store query

- **Status:** Accepted
- **Date:** 2026-12-27
- **Related:** constitution Principle I, [issue #17](https://github.com/iimranahmed/OpenRAG/issues/17)

## Context

OpenRAG indexes sources with access control (Jira, Confluence, private repositories,
databases). A user must never see, and an LLM must never be given, content that user
cannot open at the source. Filtering after retrieval ("fetch top 50, drop what the user
can't see") leaks through ranking and counts, returns too few results, and is easy to
forget on a new code path.

## Decision

We will store each chunk's permissions with the chunk (`ACL`: public flag, users,
groups) and enforce them **inside the store's query**, so invisible rows are never
returned to the caller. (The database may still visit and order hidden rows
internally, e.g. during an HNSW index scan, before the filter drops them; see
ADR 0001.) In Postgres this is the `WHERE` clause shared by vector and keyword
search:

```sql
acl_public OR %(user)s = ANY(acl_users) OR acl_groups && %(groups)s::text[]
```

Every searcher takes the caller's `Principal`; there is no unfiltered search path.
Connectors are responsible for mirroring source permissions into the `ACL`.

## Consequences

- One rule in one place per store, applied to every retrieval mode, testable directly
  (tests assert that hidden chunks never appear).
- Permission changes at the source only take effect after a re-sync of that document.
- Group membership comes from the caller's identity; in dev mode that is the
  `X-OpenRAG-User` / `X-OpenRAG-Groups` headers, which are not authentication
  ([#4](https://github.com/iimranahmed/OpenRAG/issues/4) adds real auth).
- Filtering after the HNSW scan affects result counts (see ADR 0001).
- The ACL columns are **not** indexed: a GIN index on `acl_users` or `acl_groups` is
  never used behind this predicate (the planner's choice is a sequential scan or an
  HNSW scan with the predicate as a filter, measured on 20k rows in
  [#26](https://github.com/iimranahmed/OpenRAG/issues/26), see
  [spec 007](../../specs/007-drop-unused-acl-indexes/research.md)). They were dropped
  rather than kept for write cost. Re-add one only with a measurement showing a plan
  that uses it.
- A connector that sets the wrong ACL defeats this design. The `files` and `git`
  connectors used to mark everything public ([#17](https://github.com/iimranahmed/OpenRAG/issues/17));
  they now take access from required per-source settings, see
  [ADR 0008](0008-per-source-access-settings.md).

## Alternatives considered

- **Post-filter in application code:** simple, but leaks via ranking, returns short
  pages, and every new code path must remember it.
- **One index per user or group:** strong isolation, but storage multiplies and
  membership changes force re-indexing.
- **Postgres row-level security:** attractive, but needs a database role or session
  setting per request; may be revisited for defence in depth.
