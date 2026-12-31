# Feature Specification: Remove Chunks of Deleted Source Documents

**Feature Branch**: `010-delete-removed-documents`

**Created**: 2026-12-30

**Status**: Draft

**Input**: User description: "Issue #6 — Remove chunks of deleted source documents. When a file, page or issue is deleted (or access is revoked) at the source, its chunks stay in every index. Detect deletions during sync and remove them. Short name: delete-removed-documents."

**Tracking**: [#6](https://github.com/iimranahmed/OpenRAG/issues/6)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A document deleted at the source disappears from search after the next sync (Priority: P1)

An operator syncs a folder or repository, then deletes (or renames) one file and syncs
again. The deleted file's chunks are gone from every store; search returns nothing
from it, and other documents are unaffected.

**Why this priority**: A deletion is the one change that leaves stale, possibly
sensitive content in the index forever. That is a correctness and permission problem,
not a niced-to-have.

**Independent Test**: index a folder with two files, delete one, sync again, search
for its text → no hit; the other file still found.

**Acceptance Scenarios**:

1. **Given** a synced folder with files A and B, **When** A is deleted and the source
   is synced again, **Then** no chunk of A remains in any store and B is unchanged.
2. **Given** a file is renamed, **When** the source is synced, **Then** the old id is
   removed and the new id is indexed.
3. **Given** a document was never synced, **When** a sync runs, **Then** nothing is
   deleted for it.
4. **Given** a sync runs with no deletions, **When** it reports, **Then** the result
   says 0 documents deleted.

### User Story 2 - Deletions are per source and never touch another source's content (Priority: P1)

Two sources are indexed. A sync of one source only considers document ids belonging to
that source (its name prefix) — it never deletes a document of the other source, even
if their path suffixes look alike.

**Why this priority**: Principle I and data safety: a sync must not remove another
source's indexed content.

**Independent Test**: two sources `alpha` and `beta` both have `notes.md`; deleting
`alpha/notes.md` and syncing `alpha` leaves `beta/notes.md` indexed.

**Acceptance Scenarios**:

1. **Given** two sources with similarly named documents, **When** one is synced after
   a deletion, **Then** the other source's chunks are untouched.
2. **Given** a connector that cannot list its current document ids (a stub, or a
   connector without that capability), **When** the source is synced, **Then** no
   deletions are inferred — nothing is removed (fail-safe).

### Edge Cases

- **A file that is skipped (binary or unreadable)**: it is still "at the source", so it
  is NOT deleted just because it was skipped; only ids no longer listed are removed.
- **Empty folder after deleting everything**: all its documents are removed on the
  next sync; the sync succeeds with 0 documents and N deleted.
- **A full sync (`since=None`) vs an incremental one**: deletion detection needs the
  current id list, which the files/git connectors can produce cheaply (a directory
  walk / `git ls-files`); it runs on every sync, not only full ones.
- **Source unavailable (folder missing)**: the sync fails with `SourceUnavailable`
  (409) and deletes nothing — a missing folder is not "all files deleted".
- **Access changed**: a re-sync re-emits changed files as usual; deletion detection is
  based on ids, so it is unaffected.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A connector that can enumerate its source MUST expose the document ids
  currently present (`document_ids()`), for files and git sources.
- **FR-002**: A sync MUST delete, from every store, the chunks of ids that belong to
  the source's name prefix and are no longer present, and MUST report how many
  documents were deleted (`deleted` in the sync result).
- **FR-003**: Deletion MUST be scoped per source: only ids starting with
  `<source name>:` for the source being synced. A source name MUST NOT contain `:`
  (it would make one source's ids a prefix of another's — review of #40).
- **FR-004**: A connector that cannot enumerate (stubs) MUST NOT trigger deletions
  (fail-safe: unknown means "keep").
- **FR-005**: A failed sync (e.g. source unavailable) MUST NOT delete anything.
- **FR-006**: Skipped files (binary/unreadable) MUST NOT be treated as deleted while
  they are still listed by the source.
- **FR-007**: Stores MUST expose the ids they hold for a source prefix
  (`document_ids(prefix)`), for in-memory and pgvector stores.
- **FR-008**: Automated tests MUST cover: deleting a file removes it from memory and
  pgvector stores; rename; two sources isolated; a connector without enumeration
  deletes nothing; a missing folder deletes nothing; a skipped file is not deleted.
- **FR-009**: A renamed file keeps its mtime, so an incremental fetch skips it; a sync
  MUST still emit a present-but-unindexed id, or the rename loses content (review).
- **FR-010**: Documents under a folder that could not be listed MUST NOT be treated as
  deleted (a permission problem is not a deletion); the connector exposes those prefix
  folders, and the pipeline keeps ids under them (review).
- **FR-011**: `document_ids()` MUST check the root first (`_check_root`), so a folder
  that vanished mid-sync cannot look like a mass deletion (review).

### Key Entities

- **Document id**: `<source name>:<relative path>` (existing convention).
- **Sync result**: gains `deleted` (count of documents removed in this sync).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: After deleting a file and re-syncing, a search for its text returns 0
  chunks (memory and pgvector) — verified in tests.
- **SC-002**: Another source's documents are never removed by a sync — 0 cases.
- **SC-003**: A connector that cannot enumerate deletes 0 documents.
- **SC-004**: The sync result reports the deleted count.

## Assumptions

- Only connectors that can list their source (files, git) take part in deletion
  detection; Jira/Confluence/database are stubs and do not.
- "Deleted at the source" means no longer listed by the connector's file walk /
  `git ls-files`. Permission revocation without deletion stays covered by the sync
  re-emit (spec 001).
- Removing a whole source's indexed content after it is removed from the config is out
  of scope (#6 notes removal of indexed content separately; the source record itself
  is PR #36's territory).
