# Research: Skip Binary and Unreadable Files Without Failing the Sync

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-28

No `NEEDS CLARIFICATION` items remained. Facts checked against `main` (80c3638).

## R1. How to recognise a binary file (FR-001, FR-002, FR-005)

- **Decision**: read the file's bytes once and treat it as binary if they contain a NUL
  byte (`\x00`) anywhere. Otherwise decode as UTF-8 with undecodable bytes replaced, as
  today.
- **Rationale**: a NUL byte is the classic content heuristic (Git and `grep` use it on a
  file's first ~8 KB) and catches images, archives, compiled files and most compressed
  formats. Checking the whole content, not just a prefix, also guarantees FR-005 (no NUL
  ever reaches the store), which is exactly what Postgres rejects. The connector already
  reads each file whole, so this costs one byte search per file. Content-based, so names
  and extensions don't matter (FR-002; `Makefile` indexed, binary `notes.txt` skipped).
- **Known limitation**: UTF-16/UTF-32 text contains NUL bytes and will be skipped as
  binary; rare in repositories, reported in the skipped list, and fixable later by
  BOM detection if needed. A few binary formats without NUL bytes would be indexed as
  replacement-character text; acceptable per the spec's assumptions.
- **Alternatives considered**: MIME type from the extension (`mimetypes`): judges by
  name, violating FR-002. `libmagic`/`python-magic`: a native dependency for little gain.
  Ratio of non-printable bytes: more tuning, more false positives on non-English text.
  Stripping NULs and indexing anyway: indexes garbage from binary files.

## R2. Reporting skipped files (FR-006, FR-007; US2)

- **Decision**:
  - New model `SkippedFile(path: str, reason: Literal["binary", "unreadable"])` in
    `core/models.py`.
  - The `Connector` protocol gains `skipped() -> list[SkippedFile]`: items left out by
    the last `fetch()`. `FilesConnector` (and `GitConnector` by inheritance) implements
    it; the Jira, Confluence and database stubs return `[]`.
  - `SyncResult` gains `skipped_count: int` and `skipped: list[SkippedFile]`, capped at
    the first 50 (`MAX_REPORTED_SKIPS`); `ingest()` fills them from `connector.skipped()`.
  - Each skip is logged once, at WARNING, by the connector:
    `source <name>: skipped <path> (<reason>)`.
- **Rationale**: the sync result is what operators already see (API response, CLI), so
  that's where the skip count belongs; the log carries the full list. Putting `skipped()`
  on the protocol keeps reporting uniform for future connectors (a Jira attachment that
  can't be parsed is the same situation), instead of `getattr` special cases.
- **Alternatives considered**: yielding placeholder documents for skipped files: pollutes
  the document stream and every store. Exceptions per file caught in `ingest()`: the
  pipeline can't tell a bad file from a broken source, and the generator would stop.

## R3. Unreadable files (FR-003, FR-004; US3)

- **Decision**: wrap the per-file `stat()` and read in `try/except OSError`; on error,
  record `SkippedFile(path, "unreadable")`, log it with the error, and continue.
  Errors listing the source (`git ls-files` failing, e.g. a missing repository) still
  fail the sync. (A files source with a missing folder lists nothing and syncs 0
  documents; unchanged here.)
- **Rationale**: `OSError` covers permission denied, file vanished
  (`FileNotFoundError`), is-a-directory races and I/O errors, all per-file problems.
  Whole-source problems stay loud (FR-004).

## R4. Interaction with the incremental cursor (edge case "report only when considered")

- **Decision**: a binary file's modification time advances the cursor like any other
  file, so it is considered (and reported) again only when it changes. An unreadable
  file never advances the cursor, whether `stat()` or the read failed, so it is retried
  next sync. (A file without read permission can still be `stat()`-ed, and fixing its
  permissions doesn't change its mtime; found by `/speckit-analyze`, finding U1.)
- **Revised after review of #29**: not advancing the cursor wasn't enough. Any newer
  readable file still moved the cursor past an older unreadable one, so it was never
  retried. Unreadable paths (files, and folders that can't be listed or entered, written
  with a trailing `/`) are now remembered in the cursor
  (`<mtime>|access=<fp>|retry=<base64 JSON list>`, at most 1,000) and checked again on
  every sync whatever their mtime, until they can be read. Listing errors are handled
  per path; a name that isn't valid UTF-8 is reported as `unreadable`. Files are read in
  1 MB chunks so a large binary is dropped at its first NUL byte.
- Locked folders are found by their permissions while walking the tree (`os.access`
  read + enter), not by `is_file()` raising: Python 3.14 returns False there instead
  (found by @abhinickz; verified on 3.14.11).
- **Rationale**: avoids re-reporting the same images on every sync while still retrying
  files that may become readable. The access fingerprint (spec 001) is unchanged.

## R5. Recording the decision

- **Decision**: ADR 0009 "Connectors skip items they can't index and report them; one
  bad item never fails a sync". The `Connector` protocol change makes this project-wide
  (constitution, Development Workflow step 3).
