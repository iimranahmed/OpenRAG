---

description: "Task list for 001-connector-acl (issue #17)"
---

# Tasks: Configurable, Non-Public-by-Default Access for File and Git Sources

**Input**: Design documents from `specs/001-connector-acl/`

**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md), [data-model.md](./data-model.md), [contracts/source-access-config.md](./contracts/source-access-config.md), [quickstart.md](./quickstart.md)

**Tests**: MANDATORY (constitution, Principle III). Every story's tests are written first
and must FAIL before its implementation tasks. Stories touching retrieval, ingestion or
ACLs include tests proving hidden content stays hidden (Principle I). Postgres behaviour
is tested against real pgvector (`make test-integration`).

**Organization**: grouped by user story so each can be implemented and tested on its own.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1, US2, US3 from [spec.md](./spec.md)

## Path Conventions

Single Python package: `src/openrag/`, tests in `tests/` (see plan.md, Project Structure).

---

## Phase 1: Setup

**Purpose**: confirm a green baseline before changing anything.

- [X] T001 Run `make lint typecheck test` and `make test-integration` on `001-connector-acl` (Makefile) and record that all pass before any change

---

## Phase 2: Foundational (blocking prerequisites)

**Purpose**: the `access` configuration model that every story uses.

**⚠️ CRITICAL**: no user story work starts until this phase is done.

- [X] T002 Write failing unit tests for `AccessConfig` in tests/test_access_config.py (new file, kept apart from tests/test_config.py): defaults; `data-model.md` `AccessConfig.public` accepts only YAML booleans (`"yes"` and `1` rejected, research R3 StrictBool); `AccessConfig.users` and `AccessConfig.groups` accept lists, reject a plain string, trim surrounding whitespace, reject empty names, stay case-sensitive; unknown keys (e.g. `user:`) rejected; `to_acl()` returns the equal `ACL`; a stable `fingerprint()` that ignores list order and changes when any field changes (`data-model.md` Sync cursor)
- [X] T003 Implement `AccessConfig` in src/openrag/core/config.py per `data-model.md` `AccessConfig.public`, `AccessConfig.users`, `AccessConfig.groups` (extra keys forbidden), with `to_acl()` and `fingerprint()` (first 12 hex chars of SHA-256 over public + sorted users + sorted groups); add optional `data-model.md` `SourceConfig.access` (no source-type rules yet, those are US2). T002 passes

**Checkpoint**: config can carry access settings; nothing uses them yet.

---

## Phase 3: User Story 1 - Restrict a source to named users and groups (Priority: P1) 🎯 MVP

**Goal**: a files or git source with `access` set is visible only to the listed users
and groups, in vector, keyword and hybrid search.

**Independent Test**: source restricted to group `payments`; a member finds its text,
an outsider gets nothing, in all three search modes (spec US1).

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T004 [P] [US1] Unit tests in tests/test_connectors.py: `FilesConnector` and `GitConnector` stamp every `Document.acl` with the source's configured access (users-only, groups-only, users+groups, public); no document is public unless `access.public` is true
- [X] T005 [P] [US1] Unit tests in tests/test_vector_and_hybrid.py with in-memory stores: ingest a source restricted to group `payments` plus a public source; member sees restricted content; outsider (different user, no matching group) sees none of it via `InMemoryVectorStore`, `InMemoryKeywordStore` and `HybridRetriever`; a user listed by name (not in the group) sees it (spec US1 scenarios 1–4)
- [X] T006 [P] [US1] Integration tests in tests/test_pgvector.py against real pgvector: same scenarios as T005 through `PgVectorStore.search` (vector), `search_keyword` / `keyword_searcher()` (keyword) and `HybridRetriever` over both (hybrid), with restricted and public documents ingested through `FilesConnector` + `ingest` (FR-003, FR-010)
- [X] T007 [P] [US1] Integration test in tests/test_pgvector.py for FR-008 (research R6): index ~30 restricted chunks closer to the query than 5 public chunks; an outsider asking for `top_k=5` receives all 5 public chunks in vector and hybrid search
- [X] T008 [P] [US1] API test in tests/test_api.py: app with a files source `access: {groups: [eng]}`; after sync, `/v1/search` with `X-OpenRAG-User: alice`, `X-OpenRAG-Groups: eng` returns results and with `X-OpenRAG-User: bob` returns `[]` (quickstart step 3)

### Implementation for User Story 1

- [X] T009 [US1] In src/openrag/connectors/files.py build the document ACL once from `data-model.md` `SourceConfig.access` via `AccessConfig.to_acl()` and attach it to every `Document`, replacing the hard-coded `ACL(public=True)` (research R4); until US2 lands, a source without `access` keeps today's public behaviour, marked with a `TODO(US2)` comment. T004–T008 pass
- [X] T010 [US1] Confirm src/openrag/connectors/git.py needs no change (it inherits T009); if it overrides document creation, apply the same ACL. Run `make lint typecheck test` and `make test-integration`

**Checkpoint**: restricted sources are enforced end to end; MVP of the security fix.

---

## Phase 4: User Story 2 - Sources are not public unless the operator says so (Priority: P1)

**Goal**: a files or git source without `access`, or with access that grants no one,
stops startup with an error naming the source (clarified answer A).

**Independent Test**: config with a files and a git source lacking `access` → startup
refused, both named; add access → starts (spec US2).

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [X] T011 [P] [US2] Unit tests in tests/test_access_config.py (with the AccessConfig tests) for the `data-model.md` `SourceConfig.access` rules: files/git without access → error containing the source name and the fix; access granting no one (`public: false`, no users, no groups) → error naming the source; access on another type (e.g. `jira`) → "not supported" error; two bad sources → one error naming both; `public: true` with users/groups accepted; messages match contracts/source-access-config.md (Startup errors)
- [X] T012 [P] [US2] Tests in tests/test_config.py and tests/test_api.py: `load_config()` on a YAML file with a files source lacking access raises, and `create_app()` with such a config refuses to start (FR-004); `test_example_config_parses` keeps passing with the updated example
- [X] T013 [P] [US2] CLI test in a new tests/test_cli.py using Typer's `CliRunner`: `openrag search QUERY --path DIR` still indexes and returns results, proving the CLI's throwaway source sets explicit public access (research R7, SC-004)

### Implementation for User Story 2

- [X] T014 [US2] Add the `SourceConfig` model validator in src/openrag/core/config.py: access required and must grant someone for `files`/`git`; rejected for other types; messages per contracts/source-access-config.md naming the source (research R2). Remove the `TODO(US2)` fallback in src/openrag/connectors/files.py so a connector cannot be built without access
- [X] T015 [US2] In src/openrag/cli.py give the `search --path` source `access={"public": True}` with a comment explaining it is a single-process, in-memory index (research R7)
- [X] T016 [P] [US2] Update openrag.yaml.example: `local-docs` gets `access: {public: true}`; the commented git example shows `access: {groups: [...], users: [...]}`
- [X] T017 [US2] Update existing tests that build files sources without access so they pass `access` explicitly: tests/test_api.py (`client` fixture), tests/test_connectors.py, tests/test_pgvector.py (`test_api_end_to_end_with_pgvector`), tests/test_config.py (inline YAML in `test_env_expansion`). Run `make lint typecheck test` and `make test-integration`; T011–T013 pass

**Checkpoint**: no files/git source can be indexed without explicit access.

---

## Phase 5: User Story 3 - Changing a source's access takes effect on existing content (Priority: P2)

**Goal**: after an access change, the next sync re-applies access to all of the
source's content, including unchanged files (FR-007).

**Independent Test**: index as public, change to group `payments`, sync without
touching files → outsider sees nothing; and the reverse (spec US3).

### Tests for User Story 3 (MANDATORY - write first) ⚠️

- [X] T018 [P] [US3] Unit tests in tests/test_connectors.py for the cursor (`data-model.md` Sync cursor): cursor ends with `|access=<fingerprint>`; same access + cursor → only newer files; changed access → every file re-emitted with the new ACL; older-format cursor (plain mtime) → every file re-emitted; no cursor → every file
- [X] T019 [P] [US3] API test in tests/test_api.py: sync a public source, rebuild the app with the same source now `access: {groups: [payments]}` and the previous cursor carried over (simulating persisted cursors, #5), sync without editing files → outsider gets `[]`, member gets results; and the reverse direction (spec US3 scenarios 1–2)
- [X] T020 [P] [US3] Integration test in tests/test_pgvector.py: same as T019 against real pgvector, checking that `acl_public` / `acl_groups` of every row of the source change after the second sync

### Implementation for User Story 3

- [X] T021 [US3] In src/openrag/connectors/files.py emit cursors as `<mtime>|access=<fingerprint>` and, in `fetch(since=...)`, parse the cursor; if the fingerprint is missing or differs from `AccessConfig.fingerprint()`, ignore the mtime and emit every file (research R5, `data-model.md` Sync cursor). T018–T020 pass; run `make lint typecheck test` and `make test-integration`

**Checkpoint**: all three stories work independently.

---

## Phase 6: Polish & Cross-Cutting Concerns

- [X] T022 [P] Write docs/adr/0008-per-source-access-settings.md (Accepted on merge): per-source `access` for sources without their own permissions, required and fail-at-startup, cursor fingerprint; alternatives from research R1, R2, R5. Add it to the index in docs/adr/README.md and link it from the #17 consequence in docs/adr/0002-enforce-permissions-in-the-store-query.md (research R8)
- [X] T023 [P] Constitution 1.1.1 in .specify/memory/constitution.md: remove the Principle I "Known deviation" note for #17; bump version and Last Amended (PATCH, no rule change)
- [X] T024 [P] Update docs/feature-breakdown.md: F1.2 "Configurable ACL per source" ✅ (#17); summary row and suggested order adjusted
- [X] T025 [P] README.md: add "Access control for sources" (the `access` block, default, examples, link to the contract), update the "Try it" identity-header note (headers matter once a source is restricted), and add upgrade notes: add `access:` to every files/git source before upgrading, then sync every source (spec US3 scenario 3, FR-009)
- [X] T026 Run every step of specs/001-connector-acl/quickstart.md against a local stack and fix anything that doesn't match
- [X] T027 Final gate: `make lint typecheck`, `make test`, and `make test-integration` three times in a row, all passing (Principle III); open the PR with `Closes #17` and move the board card to **In review**
- [ ] T028 After merge: add `access: {public: true}` to `local-docs` in the owner's local, gitignored openrag.yaml, restart with `make up` and re-sync, so the running stack keeps working

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)** → **Foundational (Phase 2)** → user stories → **Polish (Phase 6)**.
- **US1 (Phase 3)**: needs Phase 2 only.
- **US2 (Phase 4)**: needs Phase 2; T014 also removes the US1 fallback in files.py,
  so do it after T009.
- **US3 (Phase 5)**: needs Phase 2 and T009 (the connector builds the ACL).
- **Polish**: after the stories it documents; T027 last before the PR, T028 after merge.

### Within Each User Story

- Tests first (they must fail), then implementation, then `make lint typecheck test`
  and `make test-integration`.

### Parallel Opportunities

- T004–T008 (different test files) in parallel; T011–T013 in parallel; T018–T020 in
  parallel; T016 alongside T014/T015; T022–T025 in parallel.
- After Phase 2, US1 and US2 tests can be written in parallel; their implementations
  touch the same files (`config.py`, `files.py`), so apply them in order.

## Parallel Example: User Story 1

```bash
Task: "T004 connector ACL unit tests in tests/test_connectors.py"
Task: "T005 in-memory visibility tests in tests/test_vector_and_hybrid.py"
Task: "T006 pgvector visibility tests in tests/test_pgvector.py"
Task: "T008 API visibility test in tests/test_api.py"
```

## Implementation Strategy

### MVP First (User Story 1)

1. Phase 1–2, then Phase 3 (US1): restricted sources are enforced everywhere.
2. Stop and validate with the US1 independent test.

### Incremental Delivery

1. US1 → restricted sources work (security fix for configured sources).
2. US2 → no source can be public by accident (closes #17's default problem).
3. US3 → access changes reach already-indexed content.
4. Polish → ADR, constitution, docs, upgrade notes; one PR `Closes #17`.

US1 alone leaves unconfigured sources public, so #17 is closed only when US1 and US2
ship together; US3 is planned for the same PR.

## Notes

- [P] = different files, no unfinished dependencies.
- Commit after each task or logical group, staging files by explicit path.
- Stop at any checkpoint to validate a story independently.
