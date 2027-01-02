# 0009. Connectors skip items they can't index and report them; one bad item never fails a sync

- **Status:** Accepted
- **Date:** 2026-12-28
- **Related:** [#20](https://github.com/iimranahmed/OpenRAG/issues/20), [spec 002](../../specs/002-skip-binary-files/spec.md), [ADR 0008](0008-per-source-access-settings.md)

## Context

A sync turns a source into documents. Before this decision, any item a connector
couldn't turn into text broke the whole sync: a binary file in a Git repository was
read as text, its NUL bytes reached Postgres, and the insert failed (#20). An
unreadable file raised an exception that stopped the run. Real sources always contain
some items that can't be indexed (images, archives, files without permission,
attachments in formats nobody parses yet), so "one bad item fails everything" makes
whole sources unindexable.

## Decision

- A connector **skips** an item it can't index and keeps going. Problems with the
  source as a whole (it can't be listed or reached) still fail the sync.
- Every skip is **reported**, never silent:
  - The `Connector` protocol has `skipped() -> list[SkippedFile]`: items the last
    `fetch()` left out, each with a path and a reason (`binary`, `unreadable`).
  - The sync result carries `skipped_count` (total) and `skipped` (first 50).
  - The connector logs one WARNING per skip: `source <name>: skipped <path> (<reason>)`.
- For files and git sources: content containing a NUL byte is `binary` (judged by
  content, not name, which also guarantees no NUL is ever stored); any per-file
  `OSError` is `unreadable`. A binary file advances the sync cursor (it isn't
  re-reported until it changes); unreadable paths (files, or folders that can't be listed
  or entered) are remembered in the cursor and checked again on every sync until readable.

## Consequences

- Repositories and folders with binary files index normally; operators see exactly
  what was left out and why.
- Future connectors (Jira attachments, Confluence files) report unparseable items the
  same way, through the same fields.
- UTF-16/UTF-32 text files contain NUL bytes and are skipped as `binary`, visibly.
  PDF and Office files are skipped until parsers exist (#9).
- The sync result lists file paths, including from restricted sources. Sync is an
  operator action; it must be limited to operators once real authentication exists
  (#4).
- Content indexed from a file that later became binary or unreadable stays until
  stale-content removal exists (#6). *Addressed by [ADR 0015](0015-sync-listing-and-reconcile-contract.md):
  a sync now lists the source once and deletes the chunks of an item that can no
  longer be read when its source's access has changed.*

## Alternatives considered

- **Fail the whole sync on any bad item:** the status quo; makes real sources unindexable.
- **Strip NUL bytes and index anyway:** indexes garbage from binary files.
- **Skip silently:** hides why content is missing; against "failures are explicit".
- **Decide by file extension or MIME type:** misjudges extensionless text (`Makefile`)
  and misnamed binaries.
