# 0007. Spec-driven development with Spec Kit and a GitHub Projects board

- **Status:** Accepted (2026-12-28, with [PR #14](https://github.com/iimranahmed/OpenRAG/pull/14); constitution ratified as 1.0.0)
- **Date:** 2026-12-27
- **Related:** [PR #14](https://github.com/iimranahmed/OpenRAG/pull/14), `.specify/memory/constitution.md`, [project board](https://github.com/users/iimranahmed/projects/1)

## Context

Early features (PR #1, PR #2) were built from chat requests and shaped by review. PR #2
took seven review rounds, largely because requirements such as "upgrade existing tables
online" were never written down and agreed before coding. Much of the reasoning lived
only in commits and review threads. Work also needed a visible queue and status.

## Decision

We will develop features spec-first with GitHub's Spec Kit (v1.5.1), driven from Claude
Code, and track all work on a GitHub Projects board:

- Board columns: Backlog → Spec → Planned → In progress → In review → Done, with Area,
  Priority, Size and Spec fields.
- Per feature, on its own branch (created by the Spec Kit git extension):
  `/speckit-specify` (+ `/speckit-clarify`) → `spec.md`; `/speckit-plan` →
  `plan.md` / `research.md`; `/speckit-tasks` → `tasks.md` with mandatory test tasks;
  `/speckit-implement`; then a pull request with `Closes #N`, clean CI and review.
- A project constitution (`.specify/memory/constitution.md`) states the
  non-negotiable rules that plans are checked against.
- Project-wide decisions are recorded as ADRs in `docs/adr/`.

## Consequences

- Requirements and acceptance criteria are agreed before code, so reviews check the
  code against the spec rather than discovering the requirements.
- More documents per feature. To limit ceremony, the constitution (Development
  Workflow, step 1) lets small changes that don't change behaviour (documentation,
  typos, CI and dependency upkeep) skip spec, plan and tasks; they still go on the
  board and through a reviewed pull request.
- Spec Kit's own defaults sometimes conflict with project rules (tests "optional"),
  so the project keeps overrides in `.specify/templates/overrides/`, to be reviewed on
  each Spec Kit upgrade.
- The active feature is local state (`.specify/feature.json`), so contributors must
  point it at the right spec when switching branches.

## Alternatives considered

- **Issues and PRs only:** least process, but the PR #2 experience showed the cost of
  unwritten requirements.
- **ADRs and design docs without Spec Kit:** records decisions, but gives no structure
  from requirement to tasks and tests.
- **GitHub's classic Projects or a separate tool (Jira, Linear):** classic Projects is
  deprecated; a separate tool splits work from code.
