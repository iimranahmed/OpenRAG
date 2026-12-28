# OpenRAG Constitution

## Core Principles

### I. Permission-Aware by Default (NON-NEGOTIABLE)
Every chunk carries the access rules of its source. Retrieval MUST filter by the caller's
identity **before** scoring, and inside the data store where possible (e.g. the SQL `WHERE`
clause), so content a user cannot see is never returned, ranked, or sent to an LLM.
A connector MUST mirror source permissions; it MUST NOT default to public for a source
that has access control. Any change touching retrieval, ingestion or ACLs needs a test
proving that hidden content stays hidden.

**Known deviation:** the `files` and `git` connectors mark every document public, so an
indexed private repository or folder is visible to all users. Tracked as P0 in
[#17](https://github.com/iimranahmed/OpenRAG/issues/17); until it is fixed, index only
content every OpenRAG user may see.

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
repeatedly before merge. Every `tasks.md` MUST include test tasks ahead of the
implementation tasks they cover, even when the spec doesn't mention tests (the project's
tasks template in `.specify/templates/overrides/` enforces this; Spec Kit's own skill text
still calls tests optional, and this principle overrides it).

### IV. Check-Only Startup; Rebuild by Re-Sync
The index is derived data: it can always be rebuilt from the sources. Startup creates a
missing table with its full schema, and only *checks* an existing one: it MUST NOT
alter, backfill or rebuild existing data. If the table doesn't match the configuration
(embedding size, full-text setup), startup fails with a clear error that names the fix:
drop the table (or point at a new one) and sync again. Schema creation MUST be safe when
several instances start at once. In-place migrations of existing data are out of scope
until a spec makes the case for them and amends this principle.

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
   **Small changes** that don't change behaviour (documentation, typos, CI and
   dependency upkeep) may skip steps 2–4: they still need a card on the board (the pull
   request itself is enough) and step 5. If a small change turns out to change
   behaviour, it goes back through steps 2–4.
2. **Branch, then specify:** start from an up-to-date `main`. `/speckit-specify` first
   creates the feature branch `NNN-short-name` (Spec Kit git extension, `before_specify`
   hook), then writes `specs/NNN-feature/spec.md` on it — what and why, with acceptance
   criteria, no implementation. The spec folder MUST reuse the branch's number and name
   (branch `002-b` → `specs/002-b/`), even if `specs/` on this branch suggests a lower
   number: other features may still be unmerged. `/speckit-clarify` resolves open
   questions. Spec, plan, tasks and code all live on that one branch; nothing is
   written on `main`. Link the spec in the issue's **Spec** field; card moves to **Spec**.
3. **Plan:** `/speckit-plan` and `/speckit-tasks` produce `plan.md` and `tasks.md` (with
   test tasks, Principle III), checked against this constitution (`/speckit-analyze`
   recommended). A decision in `research.md` that is project-wide (a store, protocol,
   schema, security model, cross-cutting library or process) MUST also be recorded as an
   ADR in `docs/adr/`, in the same pull request; superseding an existing ADR needs a new
   ADR. Card moves to **Planned**.
4. **Implement:** on the same branch, `/speckit-implement`, test-first. Card moves to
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

**Version**: 1.1.0 | **Ratified**: 2026-12-28 | **Last Amended**: 2026-12-28
