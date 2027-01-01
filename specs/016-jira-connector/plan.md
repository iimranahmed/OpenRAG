# Implementation Plan: Jira Connector with Permission Mirroring

**Branch**: `016-jira-connector` | **Date**: 2026-12-31 | **Spec**: [spec.md](./spec.md)

## Summary

Replace the Jira stub (501) with a Jira Cloud connector that indexes company-managed
projects' issues and comments and mirrors Jira's browse permissions into each
document's ACL. Access is computed in the connector from the project's permission
scheme, project roles and issue security levels; because the ACL is "any of" (ADR
0002), "browse **and** security level" (and "issue **and** comment visibility") is
computed by an exact intersection rule that materialises group overlaps into users.
Users are matched by email, groups by name; unresolvable grants are skipped and
reported, never guessed, and any earlier indexed copy of a now-excluded item is
withdrawn (an empty document with the same id). Syncs are incremental by `updated`,
with a permission fingerprint in the cursor (covering every group whose members were
materialised) that forces a full re-index when permissions change. All
HTTP goes through `httpx` with retries; tests use an `httpx.MockTransport` fake Jira
plus pgvector integration tests for end-to-end permission enforcement.

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: existing only: `httpx` (HTTP + `MockTransport` for tests),
`pydantic` (config models), FastAPI/Typer (unchanged surfaces). No new packages.

**Storage**: unchanged; documents go through the existing `ingest()` into the
configured stores (pgvector + Postgres FTS reference). No schema change.

**Testing**: pytest + pytest-asyncio; `httpx.MockTransport` fake Jira
(`tests/fake_jira.py`); pgvector integration tests (`make test-integration`) for
permission enforcement through vector, keyword, hybrid and `/v1/query`.

**Target Platform**: Linux server / Docker (same as the API), macOS for development.

**Project Type**: Python web service + CLI (single project).

**Performance Goals**: first sync of a 10,000-issue project without unhandled 429s
(SC-006); incremental syncs fetch only changed issues (SC-002). Permission data costs
a handful of calls per project per sync.

**Constraints**: fail closed on any unresolvable permission (Principle I); token never
logged (FR-003); startup never contacts Jira (Principle IV / ADR 0006: the app builds
from config; Jira is contacted only by a sync).

**Scale/Scope**: tens of thousands of issues per source; a few hundred groups/roles.

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-aware by default | ACL mirrored from Jira; intersection never widens (property test); unresolved → skip + report; no public fallback; tests prove hidden issues and comments stay hidden through every retrieval mode and the answer pipeline. | ✅ |
| II. Pluggable components | New connector via `@register(SourceType.JIRA)`; shared Atlassian helpers in `connectors/atlassian/`; no caller special-casing; store/ACL filter unchanged. | ✅ |
| III. Test-first, real dependencies | Tests before code in every phase of tasks.md. Jira is a *source*, faked at the HTTP layer; the *store* path is tested against real pgvector. No timing-dependent tests (retry sleeps are injected). | ✅ |
| IV. Check-only startup | No schema change; nothing at startup talks to Jira. | ✅ |
| V. Simplicity and honesty | No Jira SDK; only Jira-needed Atlassian pieces; README marks Jira as working with stated limits (Cloud only, company-managed only, deletions via #6). | ✅ |
| Security constraints | Token from env var named in config; never in logs, errors or documents. | ✅ |
| Workflow: ADR for project-wide decisions | Permission-model mirroring (intersection, identity by email, fail closed) → new ADR 0013 in this PR. | ✅ (task) |

Re-check after Phase 1 design: unchanged, all ✅. One deliberate deviation, recorded in
research R7: a mid-sync failure (retries exhausted) raises `SourceUnavailable` after
documents were written; the connector guide is updated to say so. It does not weaken
any principle (written documents are complete and correctly permissioned; the cursor
does not advance).

## Project Structure

### Documentation (this feature)

```text
specs/016-jira-connector/
├── plan.md              # This file
├── research.md          # Phase 0: endpoints, permission resolution, cursor, errors
├── data-model.md        # Phase 1: config models, AccessTerm, intersection rule, documents
├── quickstart.md        # Phase 1: validation guide
├── contracts/
│   ├── config.md        # openrag.yaml shape and load-time errors
│   └── sync.md          # sync result, skipped reasons, 409 errors, log lines
└── tasks.md             # Phase 2 (/speckit-tasks)
```

### Source Code (repository root)

```text
src/openrag/
├── connectors/
│   ├── atlassian/               # NEW: shared with Confluence (#8)
│   │   ├── __init__.py
│   │   ├── client.py            # AtlassianClient: httpx.AsyncClient, Basic auth, retries, paging helpers
│   │   ├── adf.py               # ADF → plain text
│   │   └── identity.py          # account id → email (bulk, cached), group members (cached)
│   ├── jira/                    # REPLACES jira.py (stub)
│   │   ├── __init__.py          # JiraConnector (@register(SourceType.JIRA))
│   │   ├── access.py            # AccessTerm/AccessSet, holder resolution, intersect(), to_acl()
│   │   ├── permissions.py       # project browse grants, roles, security levels, fingerprint
│   │   └── documents.py         # issue/comment → Document
│   ├── errors.py                # SourceUnavailable: keep str locations (research R7)
│   └── __init__.py              # import path unchanged
├── core/
│   ├── config.py                # JiraOptions/JiraAuth validation for type: jira
│   └── models.py                # SkippedFile.reason += "permission_unresolved"
tests/
├── fake_jira.py                 # httpx.MockTransport fake Jira
├── test_jira_access.py          # holder resolution, intersection (incl. property test), to_acl
├── test_jira_connector.py       # fetch, documents, cursor, errors, retries, secrets
├── test_jira_permissions.py     # API-level permission scenarios (memory stores)
├── test_config.py               # Jira config validation (extend)
└── test_pgvector.py             # end-to-end permission enforcement on pgvector (extend)
docs/
├── adr/0013-mirror-source-permission-models.md   # NEW
├── adr/README.md                                 # index row
└── connectors/writing-a-connector.md             # mid-sync failure sentence; shared atlassian helpers
README.md, openrag.yaml.example, docs/feature-breakdown.md
```

**Structure Decision**: single project (existing layout). The Jira stub module
`connectors/jira.py` becomes a package `connectors/jira/` so the access logic, which is
the security-critical part, is small, separate and unit-testable on its own.

## Complexity Tracking

| Item | Why needed | Simpler alternative rejected because |
|---|---|---|
| Intersection rule with group expansion | ACL is OR-only; Jira security levels and comment visibility are AND conditions | Storing only one side leaks (level members without project access) or hides content; changing the ACL/store schema affects every store and ADR 0002 |
| `connectors/atlassian/` shared package | Confluence (#8) needs the same client, auth, identity and ADF code | Copying later duplicates security-relevant identity code; only Jira-needed functions are built now |
