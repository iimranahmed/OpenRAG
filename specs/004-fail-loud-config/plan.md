# Implementation Plan: Configuration and Source Mistakes Fail Loudly

**Branch**: `004-fail-loud-config` | **Date**: 2026-12-29 | **Spec**: [spec.md](./spec.md) | **Issues**: [#25](https://github.com/iimranahmed/OpenRAG/issues/25), [#21](https://github.com/iimranahmed/OpenRAG/issues/21), [#28](https://github.com/iimranahmed/OpenRAG/issues/28)

## Summary

Three silent failures become explicit: duplicate source names are rejected by
`OpenRAGConfig` validation; an explicitly set configuration path that doesn't exist raises
`ConfigFileError` (the implicit default still falls back to defaults); and files/git
connectors raise `SourceUnavailable` before yielding anything when the source's folder or
repository is missing, invalid or unreadable, which the sync endpoint reports as 409 and
the CLI as exit 1. See [research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: pydantic / pydantic-settings, FastAPI, Typer (existing); no new dependencies

**Storage**: unchanged

**Testing**: pytest unit tests (config, connectors, API, CLI); one pgvector integration test that a failed sync leaves indexed rows untouched

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package

**Performance Goals**: negligible (one path check per sync)

**Constraints**: errors name the setting to fix; no stack traces to callers; nothing written on a failed sync; startup never checks source paths

**Scale/Scope**: config.py, connectors (files, git, new errors module), api/app.py, cli.py; README and connector guide

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | No change to ACLs or retrieval; failed syncs write nothing. | ✅ |
| II. Source-Aware, Pluggable Components | One `SourceUnavailable` contract for all connectors; documented in the connector guide. | ✅ |
| III. Test-First, Against Real Dependencies | Tests first; the "nothing indexed changes" guarantee is tested against real pgvector. | ✅ |
| IV. Check-Only Startup | Startup only validates configuration (names, file location); source paths are checked at sync time. | ✅ |
| V. Simplicity and Honesty | Directly implements "failures are explicit"; clear messages naming the fix. | ✅ |
| Workflow | Not a project-wide decision (error convention within the existing connector contract), so no ADR; PR closes #25, #21, #28. | ✅ |

**Gate result: PASS.** **Post-design re-check: PASS** (contracts add no storage or protocol change).

## Project Structure

### Documentation (this feature)

```text
specs/004-fail-loud-config/
├── spec.md, plan.md, research.md, data-model.md, quickstart.md
├── contracts/errors.md
├── checklists/requirements.md
└── tasks.md             # Next: /speckit-tasks
```

### Source Code (repository root)

```text
src/openrag/
├── core/config.py            # unique-name validator; ConfigFileError; explicit-path logic
├── connectors/
│   ├── errors.py             # new: SourceUnavailable
│   ├── files.py              # root check before listing
│   └── git.py                # missing root / git missing / not a repo → SourceUnavailable
├── api/app.py                # sync: SourceUnavailable → 409
└── cli.py                    # --config default None; clean exit on config/source errors

tests/
├── test_config.py            # duplicates; explicit vs implicit path; unreadable file
├── test_connectors.py        # files/git source errors; empty folder still 0 docs
├── test_api.py               # 409 on sync; cursor unchanged
├── test_cli.py               # exit 1 with message
└── test_pgvector.py          # failed re-sync leaves indexed rows untouched

README.md, docs/connectors/writing-a-connector.md
```

**Structure Decision**: existing package; one small new module.

## Rollout notes

- No config changes needed. A configuration with duplicate names (which never worked)
  now refuses to start, naming them.
- Overlaps with open PR #29 (`files.py`) and PR #31 (`config.py`, `app.py`) in separate
  regions; rebase after whichever merges first.
