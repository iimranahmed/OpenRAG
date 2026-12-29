---

description: "Task list for 004-fail-loud-config (issues #25, #21, #28)"
---

# Tasks: Configuration and Source Mistakes Fail Loudly

**Input**: Design documents from `specs/004-fail-loud-config/`

**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md), [data-model.md](./data-model.md), [contracts/errors.md](./contracts/errors.md), [quickstart.md](./quickstart.md)

**Tests**: MANDATORY (constitution, Principle III). Each story's tests are written first
and must FAIL before its implementation. The "nothing indexed changes" guarantee is
tested against real pgvector.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1 (#25), US2 (#21), US3 (#28) from [spec.md](./spec.md)

---

## Phase 1: Setup

- [X] T001 Run `make lint typecheck test` and `make test-integration` on `004-fail-loud-config` (Makefile) and record a green baseline

---

## Phase 2: Foundational

No shared prerequisites: each story touches its own code path. (The `SourceUnavailable`
error is created inside US3.)

---

## Phase 3: User Story 1 - Duplicate source names are refused (Priority: P1) 🎯

**Goal**: configuration with repeated source names fails to load, listing every duplicate.

**Independent Test**: two sources named `docs` → startup refused naming `docs` (spec US1).

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T002 [P] [US1] Unit tests in tests/test_config.py: two sources named `docs` → `ValidationError` naming `docs`; `docs` ×2 and `repo` ×3 → one error naming both; `docs` and `Docs` accepted; unique names accepted; a YAML file with duplicates fails in `load_config()`; `create_app()` with such a config refuses (FR-001)

### Implementation for User Story 1

- [X] T003 [US1] In src/openrag/core/config.py add an `OpenRAGConfig` model validator enforcing `data-model.md` `OpenRAGConfig.sources[].name` uniqueness, with the message from contracts/errors.md. T002 passes; run `make lint typecheck test`

---

## Phase 4: User Story 2 - A configuration file asked for but missing is an error (Priority: P1)

**Goal**: explicit config path that isn't an existing readable file → startup error naming
it; implicit default missing → defaults as today.

**Independent Test**: `OPENRAG_CONFIG=/nope.yaml` → refused naming `/nope.yaml`; no
explicit path and no `openrag.yaml` → defaults (spec US2).

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [X] T004 [P] [US2] Unit tests in tests/test_config.py: `load_config(path)` with a missing file or a directory → `ConfigFileError` naming the path as given and resolved; `OPENRAG_CONFIG` set (environment, and in `./.env`) to a missing file → `ConfigFileError`; no `OPENRAG_CONFIG` and no `./openrag.yaml` (chdir to an empty tmp dir) → defaults; an existing but unreadable file (chmod 000, skipped as root) → `ConfigFileError` for both explicit and implicit locations. Replace the existing `test_missing_file_gives_defaults`, which asserts the old explicit-path behaviour (FR-002, FR-003; `data-model.md` Configuration location)
- [X] T005 [P] [US2] CLI tests in tests/test_cli.py: `openrag sources --config /nope.yaml` exits 1 with a message naming the file; `openrag sources` in a folder without `openrag.yaml` lists nothing and exits 0

### Implementation for User Story 2

- [X] T006 [US2] In src/openrag/core/config.py add `ConfigFileError` and the explicit/implicit logic in `load_config` per research R2 (`data-model.md` Configuration location: explicit = argument given or `config` in `Settings().model_fields_set`); in src/openrag/cli.py make `sources --config` default to `None` and turn `ConfigFileError` (and config `ValidationError`) into exit 1 with the message. T004–T005 pass; run `make lint typecheck test`

---

## Phase 5: User Story 3 - Syncing a source whose folder or repository is missing reports it (Priority: P1)

**Goal**: whole-source problems fail the sync clearly (409 / exit 1), before anything is
written; empty folders still sync.

**Independent Test**: files and git sources with missing paths → 409 naming source and
path, cursor and indexed content unchanged (spec US3).

### Tests for User Story 3 (MANDATORY - write first) ⚠️

- [X] T007 [P] [US3] Unit tests in tests/test_connectors.py: files source with a missing path, a file instead of a folder, and an unreadable folder (chmod 000, skipped as root) → `SourceUnavailable` with `source`, `path` and the matching `reason` (`data-model.md` SourceUnavailable), raised before any document; git source with a missing path, a plain (non-git) folder, and with `git` absent (monkeypatched `subprocess.run` raising `FileNotFoundError`) → `SourceUnavailable`; an existing empty folder and an empty git repo → 0 documents, no error (FR-004, FR-005, FR-007)
- [X] T008 [P] [US3] API test in tests/test_api.py: sync of a files source and a git source with missing paths → 409, `detail` names the source and path, no traceback text; after a successful sync, making the folder disappear and syncing again → 409 and the stored cursor is unchanged (FR-006, FR-008; contracts/errors.md)
- [X] T009 [P] [US3] Integration test in tests/test_pgvector.py: sync a source into real pgvector, remove its folder, sync again → 409, and every previously indexed row is still there (FR-006)
- [X] T010 [P] [US3] CLI test in tests/test_cli.py: `openrag search QUERY --path /does/not/exist` exits 1 with a message naming the folder (FR-008)

### Implementation for User Story 3

- [X] T011 [US3] Create src/openrag/connectors/errors.py with `SourceUnavailable` (`data-model.md` SourceUnavailable `source`, `path`, `reason`; message `Source '<source>': <path> <reason>`); in src/openrag/connectors/files.py check the root before listing (exists, is a folder, listable; `PermissionError` while listing → `SourceUnavailable`); in src/openrag/connectors/git.py raise it for a missing root, `FileNotFoundError` (git missing) and a non-zero `git ls-files` exit (git's first stderr line in the reason) (research R3). T007 passes
- [X] T012 [US3] In src/openrag/api/app.py map `SourceUnavailable` to 409 in the sync endpoint (cursor only stored on success, as today); in src/openrag/cli.py turn it into exit 1 with the message. T008–T010 pass; run `make lint typecheck test` and `make test-integration`

---

## Phase 6: Polish & Cross-Cutting Concerns

- [X] T013 [P] README.md: configuration notes (source names must be unique; an `OPENRAG_CONFIG` path must exist; without it the default `openrag.yaml` is optional) and the sync error (409 with what to fix); docs/connectors/writing-a-connector.md: raise `SourceUnavailable` for whole-source problems before yielding (research R4)
- [X] T014 Run specs/004-fail-loud-config/quickstart.md checks 1–4 on a local API/CLI and fix anything that doesn't match. **Run 2026-12-29:** all passed (duplicates refused by CLI and API startup; explicit typo refused, no config → empty list; sync 409 for a missing folder and a non-repo, 200 with 0 documents for an empty folder; CLI search exit 1). Fixed: the CLI message now says "Folder <path> …" instead of naming the throwaway source
- [ ] T015 Final gate: `make lint typecheck`, `make test`, `make test-integration` three times in a row; open the PR with `Closes #25`, `Closes #21`, `Closes #28`; request reviews from `abhinickz` and `tushar-karanje`; move the three board cards to **In review**

---

## Dependencies & Execution Order

- T001 → US1, US2, US3 (independent of each other; US1 and US2 both edit
  src/openrag/core/config.py, so apply T003 and T006 in order; US2 and US3 both edit
  src/openrag/cli.py, so apply T006 before T012) → Polish.

### Parallel Opportunities

- T002, T004, T005 (tests) together; T007–T010 together; T013 alongside T014 prep.

## Implementation Strategy

All three stories are P1 and small; deliver them in one PR that closes all three issues.

## Notes

- Commit after each phase, staging files by explicit path.
