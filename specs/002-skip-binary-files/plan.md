# Implementation Plan: Skip Binary and Unreadable Files Without Failing the Sync

**Branch**: `002-skip-binary-files` | **Date**: 2026-12-28 | **Spec**: [spec.md](./spec.md) | **Issue**: [#20](https://github.com/iimranahmed/OpenRAG/issues/20)

## Summary

`FilesConnector` (and `GitConnector`, which inherits it) reads every matched file as
text, so a binary file's NUL bytes reach Postgres and fail the whole sync. Read each
file's bytes once, skip it as `binary` if they contain a NUL byte, skip it as
`unreadable` on any per-file `OSError`, and keep indexing the rest. Skips are logged
per file and reported in the sync result (`skipped_count`, first 50 `skipped`), through
a new `skipped()` method on the `Connector` protocol. See [research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: standard library only for detection; FastAPI/pydantic for the response (unchanged)

**Storage**: PostgreSQL + pgvector; no schema change

**Testing**: pytest; unit tests with temporary folders and git repositories; integration test against real pgvector (`make test-integration`)

**Target Platform**: Linux server (Docker) and developer machines (macOS/Linux)

**Project Type**: Python service (REST API + CLI), single package `src/openrag`

**Performance Goals**: no measurable change: one byte search per file already read in full

**Constraints**: no new dependencies; never index NUL characters; per-file problems never fail a sync; whole-source problems still do

**Scale/Scope**: ~6 source files (models, interfaces, files connector, three stub connectors, pipeline), ADR 0009, README note; tests in connectors, pipeline/API and pgvector suites

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | Skipped files are never indexed, so they carry no ACL; access handling from spec 001 (ACL stamping, cursor fingerprint) is untouched. Existing ACL tests keep running. | ✅ |
| II. Source-Aware, Pluggable Components | Reporting goes through the `Connector` protocol (`skipped()`), so every connector reports skips the same way; stubs implement it as `[]`. | ✅ |
| III. Test-First, Against Real Dependencies | Tests first for every story; FR-009 integration test syncs a repository with a PNG into real pgvector and searches its text. | ✅ |
| IV. Check-Only Startup; Rebuild by Re-Sync | No schema or startup change. | ✅ |
| V. Simplicity and Honesty | Standard-library heuristic, no new dependency; skips are explicit in the sync result and log instead of silent; known limitation (UTF-16 text) documented. | ✅ |
| Workflow: ADR for project-wide decisions | `Connector` protocol change → ADR 0009. | ✅ planned |

**Gate result: PASS** (no violations; Complexity Tracking not needed).

**Post-design re-check**: the data model adds no storage; the contract change is
additive (old clients ignore new fields); tests cover all three stories and FR-009.
**PASS.**

## Project Structure

### Documentation (this feature)

```text
specs/002-skip-binary-files/
├── spec.md
├── plan.md              # This file
├── research.md          # R1–R5
├── data-model.md        # SkippedFile, SyncResult, Connector.skipped()
├── quickstart.md
├── contracts/
│   └── sync-result.md   # Sync response with skipped files
├── checklists/
│   └── requirements.md
└── tasks.md             # Next: /speckit-tasks
```

### Source Code (repository root)

```text
src/openrag/
├── core/
│   ├── models.py            # + SkippedFile
│   └── interfaces.py        # Connector.skipped()
├── connectors/
│   ├── files.py             # binary/unreadable detection, skip log, skipped(), cursor rule (R1, R3, R4)
│   ├── git.py               # inherits; no change expected
│   └── jira.py, confluence.py, database.py   # skipped() -> []
└── worker/
    └── pipeline.py          # SyncResult.skipped_count / skipped (cap 50)

tests/
├── test_connectors.py       # binary, NUL-in-text, Latin-1, extensionless, misnamed binary, empty, unreadable, vanished, cursor/reporting rules
├── test_api.py              # sync response carries skipped files; 50-entry cap
└── test_pgvector.py         # FR-009: git repo with a PNG syncs to pgvector; text searchable

docs/adr/0009-connectors-skip-and-report.md   # new ADR; index in docs/adr/README.md
README.md                                     # note on skipped files in the sync result
docs/feature-breakdown.md                     # F1.2 binary-files row ✅ (#20)
```

**Structure Decision**: existing single package and `tests/`; no new modules.

## Rollout notes

- Additive API change; no config change and no re-sync needed. A source that failed to
  sync before (because of a binary file) now succeeds on its next sync.
