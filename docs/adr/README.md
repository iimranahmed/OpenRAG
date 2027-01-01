# Architecture Decision Records

Short records of project-wide decisions: what was decided, why, and what it costs.
They explain *why the code looks the way it does*, so a decision is not re-argued or
undone by accident.

## When to write one

Write an ADR when a decision affects more than one feature or is expensive to reverse:
a store or protocol, the schema, the security model, a cross-cutting library, or the
development process. Feature-level choices belong in that feature's
`specs/NNN-feature/research.md` (written by `/speckit-plan`); if one of them turns out
to be project-wide, give it an ADR in the same pull request (constitution, Development
Workflow step 3).

## How

1. Copy [`template.md`](template.md) to `NNNN-short-title.md`, using the next number.
2. Open it in a pull request with status **Proposed**; it becomes **Accepted** on merge.
3. ADRs are not edited to change a decision. Write a new ADR and mark the old one
   **Superseded by NNNN**. Fixing typos or adding links is fine.

## Index

| # | Decision | Status |
|---|---|---|
| [0001](0001-postgres-pgvector-reference-store.md) | Use PostgreSQL + pgvector as the reference store | Accepted |
| [0002](0002-enforce-permissions-in-the-store-query.md) | Enforce permissions inside the store query | Accepted |
| [0003](0003-hybrid-retrieval-with-reciprocal-rank-fusion.md) | Combine retrievers with Reciprocal Rank Fusion | Accepted |
| [0004](0004-postgres-full-text-search-with-trigger.md) | Keyword search with Postgres full-text search, kept current by a trigger | Accepted |
| [0005](0005-check-only-startup-rebuild-by-resync.md) | Check-only startup; rebuild a mismatched table by re-syncing | Accepted |
| [0006](0006-build-the-app-from-config-at-startup.md) | Build the API from config at startup (app factory) | Accepted |
| [0007](0007-spec-driven-development-with-spec-kit.md) | Spec-driven development with Spec Kit and a GitHub Projects board | Accepted |
| [0008](0008-per-source-access-settings.md) | Per-source access settings for sources without their own permissions | Accepted |
| [0009](0009-connectors-skip-and-report.md) | Connectors skip items they can't index and report them; one bad item never fails a sync | Accepted |
| [0010](0010-answer-generation.md) | Answer generation: grounded prompts, numbered citations, pluggable providers | Accepted |
| [0011](0011-persist-sync-state-with-the-index.md) | Store sync state with the index it describes | Accepted |
| [0014](0014-authenticate-api-callers.md) | Authenticate API callers: OIDC tokens and client credentials, explicit dev mode | Accepted |

ADRs 0001–0007 were written on 2026-12-28, after the fact, from the code, commit
history and pull request reviews. Their dates are when each decision was made.
