# Implementation Plan: Move CI Off the Deprecated Runtime

**Branch**: `chore/ci-node24` | **Date**: 2026-12-29 | **Spec**: [spec.md](./spec.md) | **Issue**: [#13](https://github.com/iimranahmed/OpenRAG/issues/13)

**Note**: written after the change, which is in
[PR #34](https://github.com/iimranahmed/OpenRAG/pull/34). CI
upkeep may skip this step (constitution, Development Workflow, step 1).

## Summary

CI warns that two GitHub Actions run on the deprecated Node 20. Update both to their
latest major versions, which run on Node 24: `actions/checkout` v4 → v7 and
`actions/setup-python` v5 → v7. None of the breaking changes in between affect this
workflow, so nothing else in it changes. See [research.md](./research.md).

## Technical Context

**Language/Version**: GitHub Actions workflow (YAML); project Python versions unchanged (3.11, 3.12, 3.13)

**Primary Dependencies**: `actions/checkout@v7`, `actions/setup-python@v7`

**Storage**: N/A (the pgvector service used by the tests is unchanged)

**Testing**: the pull request's CI run (research R4)

**Target Platform**: GitHub-hosted `ubuntu-latest` runners

**Project Type**: CI configuration of a Python service

**Performance Goals**: N/A

**Constraints**: check names stay the same, because the merge rules on `main` require them; no step removed or weakened

**Scale/Scope**: 2 lines in 1 workflow file, 2 lines in the feature breakdown

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default (non-negotiable) | Retrieval, ingestion and ACLs untouched. | ✅ |
| II. Source-Aware, Pluggable Components | No component changes. | ✅ |
| III. Test-First, Against Real Dependencies | No behaviour change, so no new test. CI still runs the full suite against real pgvector, and its run is the check for this change (R4). | ✅ |
| IV. Check-Only Startup; Rebuild by Re-Sync | Not affected. | ✅ |
| V. Simplicity and Honesty | The smallest change that removes the warning; the status document is updated with it. | ✅ |
| Technical constraints | `ruff`, `mypy --strict` and tests on all supported Python versions still run. | ✅ |
| Workflow: branch, then specify | The spec and plan were written after the change, and PR #34's branch isn't numbered. Allowed: small changes may skip steps 2–4. | ✅ exempt |

**Gate result: PASS** (no violations; Complexity Tracking not needed).

**Post-design re-check (after Phase 1)**: nothing added by the design. **PASS.**

## Project Structure

### Documentation (this feature)

```text
specs/005-ci-node24-actions/
├── spec.md              # Feature spec (/speckit-specify)
├── plan.md              # This file
├── research.md          # Decisions R1–R5
├── quickstart.md        # How to validate the change
└── checklists/
    └── requirements.md  # Spec quality checklist
```

No `data-model.md` (no data involved) and no `contracts/` (no external interface changes).

### Source Code (repository root)

```text
.github/workflows/ci.yml       # the two `uses:` lines (R1)
docs/feature-breakdown.md      # issue #13 marked as done (FR-005)
```

**Structure Decision**: configuration and documentation only; nothing under `src/` or
`tests/` changes.
