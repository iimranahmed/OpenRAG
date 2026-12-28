# Implementation Plan: Configurable, Non-Public-by-Default Access for File and Git Sources

**Branch**: `001-connector-acl` | **Date**: 2026-12-28 | **Spec**: [spec.md](./spec.md) | **Issue**: [#17](https://github.com/iimranahmed/OpenRAG/issues/17)

## Summary

Files and git sources currently stamp every document `public`. Add a validated
`access` block (`public`, `users`, `groups`) to each source in `openrag.yaml`, required
for `files` and `git`: a missing or empty block stops startup with an error naming the
source (clarified answer A). `FilesConnector` (and `GitConnector` through inheritance)
applies the configured ACL to every document; the existing store-level filtering
(ADR 0002) then enforces it in vector, keyword and hybrid search unchanged. A
fingerprint of the access settings in the sync cursor makes an access change re-apply
to unchanged files on the next sync. See [research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: pydantic 2 (config models), FastAPI (startup via `create_app`), Typer (CLI), psycopg 3 + pgvector (store; unchanged)

**Storage**: PostgreSQL + pgvector; no schema change (ACL columns already exist)

**Testing**: pytest; unit tests with in-memory stores; integration tests against real pgvector via `OPENRAG_TEST_PG_URL` (`make test-integration`)

**Target Platform**: Linux server (Docker) and developer machines (macOS/Linux)

**Project Type**: Python service (REST API + CLI) in a single package, `src/openrag`

**Performance Goals**: No search-latency change (filtering is already in the query). An access change costs one full re-index of that source.

**Constraints**: Fail closed: no files/git content may be indexed without explicit access. Errors must name the source. No new runtime dependencies.

**Scale/Scope**: ~5 source files changed, 1 ADR, config example, README; tests across config, connectors, cursor and the three search modes.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default (non-negotiable) | Removes the files/git public default; access mirrors configuration; enforcement stays in the store query; tests prove hidden content stays hidden in all search modes (FR-010). Removes the "known deviation" note. | ✅ |
| II. Source-Aware, Pluggable Components | `access` is generic on `SourceConfig` but only accepted where the source has no permission model of its own; connectors with source permissions (Jira, Confluence) are unaffected. No store or retriever changes. | ✅ |
| III. Test-First, Against Real Dependencies | Tests written first: config validation, connector ACL, cursor fingerprint (unit); visibility in vector/keyword/hybrid against real Postgres (integration), plus the "hidden rows don't shrink results" check (FR-008). | ✅ |
| IV. Check-Only Startup; Rebuild by Re-Sync | No schema change and no startup migration. Startup only validates configuration. Existing content picks up new ACLs on the next sync (re-sync), as the principle prescribes. | ✅ |
| V. Simplicity and Honesty | Reuses the existing `ACL` model and filters; one new config model; cursor fingerprint instead of a new store operation. README and upgrade notes state the breaking change plainly. | ✅ |
| Technical constraints | ruff + mypy --strict; no new dependencies; dev identity headers unchanged. | ✅ |
| Workflow: ADR for project-wide decisions | ADR 0008 records the per-source access model and fail-at-startup rule (security model). | ✅ planned |

**Gate result: PASS** (no violations; Complexity Tracking not needed).

**Post-design re-check (after Phase 1)**: data model adds no schema change (IV ✅);
contract errors name the source and fix (V ✅); the integration test design covers all
three search modes and FR-008 (I, III ✅). **PASS.**

## Project Structure

### Documentation (this feature)

```text
specs/001-connector-acl/
├── spec.md              # Feature spec (/speckit-specify)
├── plan.md              # This file
├── research.md          # Phase 0 decisions R1–R8
├── data-model.md        # AccessConfig, SourceConfig validation, cursor format
├── quickstart.md        # How to validate the feature end to end
├── contracts/
│   └── source-access-config.md   # The `access` block users write in openrag.yaml
├── checklists/
│   └── requirements.md  # Spec quality checklist
└── tasks.md             # Next: /speckit-tasks
```

### Source Code (repository root)

```text
src/openrag/
├── core/
│   └── config.py            # + AccessConfig; SourceConfig.access + validator (R1–R3)
├── connectors/
│   ├── files.py             # ACL from config.access; cursor with access fingerprint (R4, R5)
│   └── git.py               # inherits; no change expected
└── cli.py                   # `search --path`: explicit access {public: true} (R7)

tests/
├── test_config.py           # access validation: missing, empty, wrong types, other types (FR-004, FR-006)
├── test_connectors.py       # document ACLs; cursor fingerprint → full re-emit (FR-002, FR-007)
├── test_api.py              # startup refuses bad config; outsider gets nothing via API (US1, US2)
├── test_vector_and_hybrid.py# in-memory: restricted source hidden in vector/keyword/hybrid
└── test_pgvector.py         # Postgres: same, plus hidden rows don't shrink results (FR-008, FR-010)

docs/adr/0008-per-source-access-settings.md   # new ADR (R8)
docs/adr/README.md, docs/adr/0002-*.md        # index; link to 0008
docs/feature-breakdown.md                     # #17 done
.specify/memory/constitution.md               # 1.1.1: remove #17 known-deviation note
openrag.yaml.example, README.md               # access examples, "Access control" section, upgrade notes
```

**Structure Decision**: single existing Python package (`src/openrag`) and `tests/`;
no new modules. Existing tests that build files sources (`test_api.py`,
`test_connectors.py`, `test_pgvector.py`, `test_config.py`) are updated to pass
`access`, since construction without it becomes an error.

## Rollout notes

- **Breaking for existing configs**: every files/git source needs `access:` before
  upgrading. README upgrade notes and the example config cover it; the owner's local
  `openrag.yaml` must be updated when this merges.
- Content indexed before the upgrade keeps `public` until its source is synced again
  (spec US3 scenario 3); upgrade notes say to sync every source after upgrading.
