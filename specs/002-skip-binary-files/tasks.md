---

description: "Task list for 002-skip-binary-files (issue #20)"
---

# Tasks: Skip Binary and Unreadable Files Without Failing the Sync

**Input**: Design documents from `specs/002-skip-binary-files/`

**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md), [data-model.md](./data-model.md), [contracts/sync-result.md](./contracts/sync-result.md), [quickstart.md](./quickstart.md)

**Tests**: MANDATORY (constitution, Principle III). Each story's tests are written first
and must FAIL before its implementation. Postgres behaviour (FR-009) is tested against
real pgvector (`make test-integration`).

**Organization**: grouped by user story so each can be implemented and tested on its own.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1, US2, US3 from [spec.md](./spec.md)

## Path Conventions

Single Python package: `src/openrag/`, tests in `tests/` (see plan.md, Project Structure).

---

## Phase 1: Setup

- [ ] T001 Run `make lint typecheck test` and `make test-integration` on `002-skip-binary-files` (Makefile) and record a green baseline

---

## Phase 2: Foundational (blocking prerequisites)

**Purpose**: the `SkippedFile` model and the `Connector.skipped()` hook every story uses.

- [ ] T002 [P] Write failing tests: in tests/test_models.py, `SkippedFile` requires `path` and accepts only the reasons `binary` and `unreadable`; in tests/test_connectors.py, the Jira, Confluence and database connectors' `skipped()` return `[]` and a fresh `FilesConnector` returns `[]` before any fetch
- [ ] T003 Implement `SkippedFile` in src/openrag/core/models.py per `data-model.md` `SkippedFile.path` and `SkippedFile.reason`; add `skipped()` to the `Connector` protocol in src/openrag/core/interfaces.py per `data-model.md` `Connector.skipped()`; implement `skipped()` returning `[]` in src/openrag/connectors/jira.py, src/openrag/connectors/confluence.py, src/openrag/connectors/database.py, and returning the last fetch's skips (initially `[]`) in src/openrag/connectors/files.py. T002 passes

**Checkpoint**: the reporting hook exists; nothing is skipped yet.

---

## Phase 3: User Story 1 - A repository with binary files syncs and its text is searchable (Priority: P1) 🎯 MVP

**Goal**: binary files are left out, text files are indexed, the sync succeeds.

**Independent Test**: sync a git repository with text files and a PNG into real pgvector;
the sync succeeds and the text is searchable (spec US1).

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [ ] T004 [P] [US1] Unit tests in tests/test_connectors.py: a git repo with a tracked PNG and a Markdown file yields only the Markdown document, and `skipped()` reports `SkippedFile("logo.png", "binary")`; a files source with `include: ["**/*"]` behaves the same; a binary file named `notes.txt` is skipped; an extensionless text file (`Makefile`) and an empty file are indexed; a Latin-1 text file is indexed with replacement characters; a text file containing one NUL byte is skipped as binary; no emitted `Document.content` contains `\x00` (FR-001, FR-002, FR-005, FR-008)
- [ ] T005 [P] [US1] Integration test in tests/test_pgvector.py: ingest a git repo containing a PNG and a text file into a real pgvector table through `GitConnector` + `ingest`; the sync completes and a public search for the text file's phrase returns it (FR-009, SC-001)
- [ ] T006 [P] [US1] Unit test in tests/test_connectors.py for research R4: after a first sync, an incremental fetch with the returned cursor emits nothing and `skipped()` is `[]` (an unchanged binary file is not reported again); touching the binary file makes it reported again

### Implementation for User Story 1

- [ ] T007 [US1] In src/openrag/connectors/files.py read each file's bytes once; if they contain `b"\x00"`, record `SkippedFile(rel, "binary")`, log a WARNING `source <name>: skipped <rel> (binary)`, advance the cursor timestamp, and continue; otherwise decode UTF-8 with `errors="replace"` and emit the document as before. Reset the skip list at the start of each `fetch()` (research R1, R4). T004–T006 pass
- [ ] T008 [US1] Confirm src/openrag/connectors/git.py needs no change (it inherits T007); run `make lint typecheck test` and `make test-integration`

**Checkpoint**: repositories with binary files index successfully.

---

## Phase 4: User Story 2 - The operator can see which files were skipped (Priority: P2)

**Goal**: skips appear in the sync result (count + first 50) and the log.

**Independent Test**: sync a source with 2 binary files and 1 text file; the result
reports 1 document, `skipped_count` 2 with both paths and reasons; the log has 2 entries.

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [ ] T009 [P] [US2] Unit tests in tests/test_connectors.py using `ingest`: 2 binary + 1 text → `documents == 1`, `skipped_count == 2`, `skipped` lists both with reason `binary`; 60 binary files + 1 text → `skipped_count == 60` and `len(skipped) == 50`; nothing skipped → `skipped_count == 0`, `skipped == []` (FR-006)
- [ ] T010 [P] [US2] API test in tests/test_api.py: `POST /v1/sources/{name}/sync` on a source with a binary file returns `skipped_count` and `skipped` exactly as in contracts/sync-result.md
- [ ] T011 [P] [US2] Log test in tests/test_connectors.py with `caplog`: one WARNING per skipped file, each containing the source name, the relative path and the reason (FR-007)

### Implementation for User Story 2

- [ ] T012 [US2] In src/openrag/worker/pipeline.py add `MAX_REPORTED_SKIPS = 50` and the `data-model.md` `SyncResult.skipped_count` and `SyncResult.skipped` fields; after the fetch loop, set them from `connector.skipped()` (count = full total, list = first 50). T009–T011 pass; run `make lint typecheck test`

**Checkpoint**: operators can see every skip and why.

---

## Phase 5: User Story 3 - One unreadable file never fails the rest of the sync (Priority: P2)

**Goal**: per-file read errors are skipped as `unreadable`; whole-source errors still fail.

**Independent Test**: a folder with one file lacking read permission syncs; the other
files are indexed and the unreadable one is reported (spec US3).

### Tests for User Story 3 (MANDATORY - write first) ⚠️

- [ ] T013 [P] [US3] Unit tests in tests/test_connectors.py: a file with no read permission (`chmod 000`; skipped when running as root) is reported as `unreadable` and the other files are indexed; a file that vanishes between listing and reading (monkeypatched read raising `FileNotFoundError`) is reported as `unreadable`; a file whose `stat()` fails does not advance the cursor, so it is retried on the next incremental sync; a git source whose repository doesn't exist still raises (FR-003, FR-004, research R3/R4)

### Implementation for User Story 3

- [ ] T014 [US3] In src/openrag/connectors/files.py wrap each file's `stat()` and read in `try/except OSError`: record `SkippedFile(rel, "unreadable")`, log a WARNING with the OS error, and continue; do not advance the cursor when `stat()` failed (research R3, R4). T013 passes; run `make lint typecheck test` and `make test-integration`

**Checkpoint**: all three stories work independently.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [ ] T015 [P] Write docs/adr/0009-connectors-skip-and-report.md (Accepted on merge): connectors skip items they can't index, report them through `Connector.skipped()` and the sync result, and never fail a sync for one item; alternatives from research R1–R2. Add it to the index in docs/adr/README.md (research R5)
- [ ] T016 [P] README.md: describe `skipped_count` / `skipped` in the sync result and the binary/unreadable rule (link contracts/sync-result.md); docs/feature-breakdown.md: Git row ✅ (#20), summary row and suggested order updated
- [ ] T017 [P] Tick T028 in specs/001-connector-acl/tasks.md (done after PR #23 merged; promised to be ticked in the next PR that touches specs)
- [ ] T018 [P] Open an issue for the existing behaviour noted in spec Assumptions: a files source whose folder does not exist syncs 0 documents without an error; add it to the board (Backlog)
- [ ] T019 Run specs/002-skip-binary-files/quickstart.md against a local API, including SC-004 (this repository as a git source), and fix anything that doesn't match
- [ ] T020 Final gate: `make lint typecheck`, `make test`, `make test-integration` three times in a row; open the PR with `Closes #20` and move the board card to **In review**

---

## Dependencies & Execution Order

- **Setup (T001)** → **Foundational (T002–T003)** → stories → **Polish**.
- **US1** needs Phase 2. **US2** needs Phase 2 and T007 (skips exist to report).
  **US3** needs Phase 2 and T007 (same read path in files.py).
- T007, T012 and T014 edit different parts of the flow but T007 and T014 share
  `files.py`: apply them in order.
- T020 is last before the PR.

### Parallel Opportunities

- T002 tests across two files; T004–T006 together; T009–T011 together; T015–T018 together.

## Parallel Example: User Story 1

```bash
Task: "T004 binary/text detection tests in tests/test_connectors.py"
Task: "T005 pgvector sync with a PNG in tests/test_pgvector.py"
```

## Implementation Strategy

1. MVP: Phase 1–2, then US1 → repositories with binary files sync (fixes #20).
2. US2 → skips are visible (Principle V: no silent failures).
3. US3 → unreadable files can't stop a sync either.
4. Polish → ADR, docs, follow-up issue; one PR `Closes #20`.

## Notes

- [P] = different files, no unfinished dependencies.
- Commit after each phase, staging files by explicit path.
