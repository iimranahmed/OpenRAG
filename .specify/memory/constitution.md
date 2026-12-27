# OpenRAG Constitution

> **Status: DRAFT** — proposed from the practices already used in this repository.
> Review and amend it (or run `/speckit-constitution`), then set the ratification date.

## Core Principles

### I. Permission-Aware by Default (NON-NEGOTIABLE)
Every chunk carries the access rules of its source. Retrieval MUST filter by the caller's
identity **before** scoring, and inside the data store where possible (e.g. the SQL `WHERE`
clause), so content a user cannot see is never returned, ranked, or sent to an LLM.
A connector MUST mirror source permissions; it MUST NOT default to public for a source
that has access control. Any change touching retrieval, ingestion or ACLs needs a test
proving that hidden content stays hidden.

### II. Source-Aware, Pluggable Components
Sources, parsers, chunkers, embedders, stores and models sit behind the protocols in
`src/openrag/core/interfaces.py` and are chosen in `openrag.yaml`. Each source is handled
on its own terms (code by symbol, tickets by thread, wikis by section, databases by
schema). New backends plug in through the registry or factory, not by special-casing
callers. Swapping a backend MUST NOT change retrieval semantics, ACL enforcement included.

### III. Test-First, Against Real Dependencies
Behaviour is specified by tests written with or before the code. Bug fixes include a
regression test that fails without the fix. Code that talks to Postgres/pgvector (or any
other store) is tested against the real service, not mocks: integration tests run in CI
and locally via `make test-integration`. Timing-dependent tests MUST be shown to pass
repeatedly before merge.

### IV. Safe, Online Schema Changes
Startup MUST NOT run long or blocking work on existing data. Schema changes on a
populated table are metadata-only, run under a short `lock_timeout`, and are skipped
entirely when nothing needs changing. Backfills run in the background, in batches,
resumable, and coordinated between instances. Indexes on existing tables are built
`CONCURRENTLY`. Changes MUST stay correct while old and new versions run side by side
(rolling upgrades) and with more than one instance.

### V. Simplicity and Honesty
Build the smallest thing that meets the spec; no speculative abstractions. Documentation
(README "What works today", API docs) describes what actually works; stubs and planned
features are labelled as such. Failures are explicit: clear error messages over silent
fallbacks.

## Technical Constraints

- **Language & quality gates:** Python ≥ 3.11; `ruff` (lint + format) and `mypy --strict`
  MUST pass. CI runs the full test suite on all supported Python versions.
- **Storage:** PostgreSQL with pgvector is the reference store (vectors + full-text on one
  table). Other stores are optional plug-ins.
- **Models:** provider-agnostic. No API key is required to develop or run tests (offline
  embedder for dev); real providers are configured, never hard-coded.
- **Security:** secrets come from the environment or a secret manager, never from the
  repository. Database access for text-to-SQL is read-only with limits and timeouts.
  Dev-mode identity headers MUST NOT be used in production.
- **Configuration:** `openrag.yaml` + environment variables; the app builds from config at
  startup (app factory), never at import time.

## Development Workflow

1. **Board first:** every piece of work is an issue on the OpenRAG GitHub Project
   (Backlog → Spec → Planned → In progress → In review → Done).
2. **Specify:** `/speckit-specify` (and `/speckit-clarify` for open questions) produces
   `specs/NNN-feature/spec.md` — what and why, with acceptance criteria, no implementation.
   Link it in the issue's **Spec** field; card moves to **Spec**.
3. **Plan:** `/speckit-plan` and `/speckit-tasks` produce `plan.md` and `tasks.md`, checked
   against this constitution (`/speckit-analyze` recommended). Card moves to **Planned**.
4. **Implement:** on a feature branch, `/speckit-implement`, test-first. Card moves to
   **In progress**.
5. **Review:** open a PR that says `Closes #N`; CI and a code review must be clean before
   merge, and review findings are fixed with regression tests. Card moves to **In review**,
   then to **Done** automatically when merged.

## Governance

This constitution takes precedence over other practices in this repository. Plans and
reviews check compliance with it; any deviation is written down in the plan with its
justification. Amendments are made by pull request that updates this file and its
version (MAJOR: principle removed or redefined; MINOR: principle or section added;
PATCH: wording), together with any templates or docs they affect.

**Version**: 0.1.0 (draft) | **Ratified**: _pending review_ | **Last Amended**: 2026-12-27
