# 0008. Per-source access settings for sources without their own permissions

- **Status:** Accepted
- **Date:** 2026-12-28
- **Related:** [#17](https://github.com/iimranahmed/OpenRAG/issues/17), [spec 001](../../specs/001-connector-acl/spec.md), [ADR 0002](0002-enforce-permissions-in-the-store-query.md), [ADR 0005](0005-check-only-startup-rebuild-by-resync.md)

## Context

ADR 0002 enforces each chunk's ACL inside the store query, but an ACL is only as good
as the connector that sets it. Sources such as Jira or Confluence have a permission
model to mirror; a local folder or a Git working tree does not. The `files` and `git`
connectors therefore stamped every document `public`, so indexing a private repository
made it searchable by every OpenRAG user (#17), against constitution Principle I.

## Decision

For sources with no permission model of their own (`files`, `git`), access is declared
in configuration and is **required**:

```yaml
- type: git
  name: payments-service
  options: { path: ~/code/payments-service }
  access: { groups: [payments], users: [alice] }   # or { public: true }
```

- `access` maps one-to-one to `ACL` (`public`, `users`, `groups`); the connector stamps
  it on every document, and ADR 0002's query filter does the rest.
- A files/git source without `access`, or with `access` that grants no one, makes
  configuration loading fail with an error naming the source. Validation lives in
  `SourceConfig`, so the API, the CLI and any other entry point refuse such a config.
  `public` must be a real boolean; unknown keys are errors.
- `access` on a source type that has its own permissions is rejected.
- The sync cursor records a fingerprint of the access settings
  (`<mtime>|access=<fingerprint>`); when it changes, the next sync re-indexes the whole
  source so unchanged files get the new ACL too.

## Consequences

- No files/git content can be indexed without someone deciding who may see it.
  "Public" is an explicit choice, visible in the config.
- **Breaking change:** existing configs need `access:` on every files/git source
  before upgrading. Content indexed earlier keeps its old (public) ACL until its source
  is synced again; the upgrade notes say to sync every source after upgrading.
- Changing a source's access costs one full re-index (and re-embedding) of that source.
- Access is per source, not per path; different rules for parts of a repository need
  separate sources.
- Names are matched exactly (case-sensitive) against the caller's identity, which in
  dev mode comes from the `X-OpenRAG-User` / `X-OpenRAG-Groups` headers (#4 adds real
  authentication and identity mapping).

## Alternatives considered

- **Default to public, allow opting out:** the status quo; one forgotten setting
  exposes private content.
- **Accept a source without access but make it visible to no one:** nothing breaks on
  upgrade, but search silently returns nothing, which looks like a bug (rejected in
  spec 001's clarification).
- **Access inside the free-form `options`:** not validated, so typos would slip through.
- **A store-level "rewrite ACL for this source" operation** instead of the cursor
  fingerprint: faster (no re-embedding) but adds a second ACL write path to every store.
