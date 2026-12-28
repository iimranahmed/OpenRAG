# Feature Specification: Skip Binary and Unreadable Files Without Failing the Sync

**Feature Branch**: `002-skip-binary-files`

**Created**: 2026-12-28

**Status**: Draft

**Input**: User description: "Issue #20 — Git connector fails on binary files. GitConnector includes **/* by default and FilesConnector reads every matched file as text. Binary files (images, archives, compiled files) come through with NUL characters, which Postgres rejects ('PostgreSQL text fields cannot contain NUL (0x00) bytes'). The pipeline doesn't handle that error, so one binary file in a repository is expected to fail the whole sync. Reproduced: a tracked PNG yields a Document whose content contains \x00. Expected: binary files are skipped (e.g. NUL byte in the first few KB, or a non-text MIME type) and logged, and one bad file never fails the rest of the sync. Test: a repository with a binary file syncs to Postgres, and its text files are searchable. Short name: skip-binary-files."

**Tracking**: [#20](https://github.com/iimranahmed/OpenRAG/issues/20) (reported by @tushar-karanje in the review of #19)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A repository with binary files syncs and its text is searchable (Priority: P1)

An operator indexes a Git repository (or folder) that, like most real repositories,
contains images, archives or compiled files next to its code and documentation. The
sync completes, every text file is indexed and searchable, and the binary files are
left out instead of breaking the sync.

**Why this priority**: Today a single binary file can make the whole sync of a source
fail, so real repositories can't be indexed at all with the default settings. This is
the bug.

**Independent Test**: Sync a repository containing text files and at least one binary
file (e.g. a PNG) into the real production database; the sync succeeds and a search
for text from the text files finds it.

**Acceptance Scenarios**:

1. **Given** a git source whose tracked files include text files and a PNG image,
   **When** the source is synced, **Then** the sync completes successfully and every
   text file is indexed.
2. **Given** the same source after the sync, **When** an allowed user searches for a
   phrase from one of its text files, **Then** that file's content is returned.
3. **Given** the same source, **When** the indexed content is inspected, **Then** no
   content from the binary file is present.
4. **Given** a files source configured to include all files (`**/*`), **When** it
   contains binary files, **Then** the same behaviour applies.

---

### User Story 2 - The operator can see which files were skipped (Priority: P2)

After a sync, the operator can tell how many files were left out and which ones, so a
surprising gap in search results ("why can't I find this document?") can be explained
without reading the code.

**Why this priority**: Skipping silently would trade a loud failure for a quiet one,
against the project's "failures are explicit" rule (constitution, Principle V). It is
secondary to making the sync work at all.

**Independent Test**: Sync a source with two binary files and one text file; the sync
result reports 2 skipped files and names them, and the operator log has one entry per
skipped file with the reason.

**Acceptance Scenarios**:

1. **Given** a source with 2 binary files and 1 text file, **When** it is synced,
   **Then** the sync result reports 1 document indexed and 2 files skipped, listing the
   skipped files' paths (relative to the source) and the reason ("binary").
2. **Given** the same sync, **When** the operator looks at the system log, **Then**
   there is one entry per skipped file naming the source, the file and the reason.
3. **Given** a source with many skipped files, **When** it is synced, **Then** the
   sync result stays readable: it reports the total count and lists at most the first
   50 skipped paths.

---

### User Story 3 - One unreadable file never fails the rest of the sync (Priority: P2)

Besides binary files, a single file can fail to be read for other reasons: it was
deleted or renamed while the sync was running, or the service lacks permission to read
it. Such a file is skipped and reported like a binary file, and the rest of the source
is still indexed.

**Why this priority**: Same principle as US1 (one bad file must not stop a source),
for failures that are rarer but just as fatal today.

**Independent Test**: Sync a folder where one file can't be read (no read permission);
the sync completes, the other files are indexed, and the unreadable file is reported as
skipped with its reason.

**Acceptance Scenarios**:

1. **Given** a source where one file has no read permission, **When** it is synced,
   **Then** the other files are indexed and the unreadable file is reported as skipped
   with the reason ("unreadable").
2. **Given** a file that disappears between being listed and being read, **When** the
   source is synced, **Then** the sync completes and the file is reported as skipped.

### Edge Cases

- **Text that isn't UTF-8** (e.g. Latin-1): still indexed as today; characters that
  can't be decoded are replaced. Only files that look binary are skipped.
- **A text file containing a stray NUL character**: treated as binary and skipped
  (reported), because content with NUL characters cannot be stored.
- **UTF-16 / UTF-32 text**: contains NUL bytes, so it is skipped and reported as
  binary (today it fails the sync). A known limitation; encoding detection could be
  added later.
- **Empty files**: indexed as today (they are not binary).
- **Binary file with a text-like name** (e.g. a compiled file named `notes.txt`): judged
  by its content, not its name, so it is skipped.
- **Text file with an unusual or missing extension** (e.g. `Makefile`, `LICENSE`,
  `.env.example`): judged by content, so it is indexed.
- **A file that was text and is now binary**: skipped from now on; chunks indexed from
  its earlier text version are not removed by this feature (removing stale content is
  #6).
- **Incremental sync**: a skipped file is reported each time it is considered (new or
  changed since the last sync), not on every sync.
- **Access rules (spec 001)** are unaffected: skipped files are never indexed, so they
  never carry an ACL. The sync result does list skipped **paths**, also for restricted
  sources; sync is an operator action, to be limited to operators with real
  authentication (#4).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Files and git sources MUST skip files whose content is binary instead of
  indexing them as text.
- **FR-002**: Whether a file is binary MUST be decided from its content, so names and
  extensions neither cause text files to be skipped nor let binary files through.
- **FR-003**: A file that cannot be read (missing, permission denied, other read error)
  MUST be skipped, and the sync of the remaining files MUST continue.
- **FR-004**: No skipped or unreadable file may cause the sync of its source to fail;
  a sync fails only for problems affecting the whole source (e.g. a git source whose
  repository can't be listed).
- **FR-005**: Indexed content MUST never contain NUL characters, whatever its source
  file contained.
- **FR-006**: The sync result MUST report the number of skipped files and list their
  paths (relative to the source) with a reason (`binary` or `unreadable`), listing at
  most 50 paths.
- **FR-007**: Each skipped file MUST be recorded in the system log with the source
  name, the file path and the reason.
- **FR-008**: Text files in single-byte encodings that are not valid UTF-8 (e.g.
  Latin-1, Windows-1252) MUST continue to be indexed as today (undecodable characters
  replaced).
- **FR-009**: Automated tests MUST demonstrate, against the real database used in
  production, that a source containing binary files syncs successfully and its text
  files are searchable.

### Key Entities

- **Sync result**: the outcome of syncing one source, already reporting documents,
  chunks and the cursor; now also the number of skipped files and a bounded list of
  skipped files with their reasons.
- **Skipped file**: a file of a source left out of a sync; has a path relative to the
  source and a reason (`binary`, `unreadable`).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A repository containing binary files syncs successfully in 100% of test
  runs, and 100% of its text files are searchable afterwards.
- **SC-002**: 0 binary files are indexed in the test scenarios, and 0 text files with
  unusual or missing extensions are skipped.
- **SC-003**: After any sync, an operator can name every skipped file and why from the
  sync result or the log, without reading the code.
- **SC-004**: Syncing this project's own repository as a git source with the default
  settings (include all files) completes successfully.

## Assumptions

- Binary detection uses a well-known content heuristic (looking at the beginning of
  each file); occasional misjudgements of exotic formats are acceptable, and the
  operator can always narrow `include` patterns.
- Extracting text from binary document formats (PDF, Office) is out of scope; those
  files are skipped like any other binary file until #9 adds parsers for them.
- Size limits for very large text files are out of scope.
- Skipped files are reported per sync; there is no persistent record of them (sync
  state persistence is #5).
- Removing chunks of files that became binary or were deleted is out of scope (#6).
- A files source whose folder does not exist currently syncs 0 documents without an
  error (a git source fails). That existing behaviour is unchanged here and worth its
  own issue.
