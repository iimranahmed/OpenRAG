# Research: Move CI Off the Deprecated Runtime

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-29

No `NEEDS CLARIFICATION` items. Release facts are from the actions' GitHub releases and
`action.yml` files, read on 2026-12-29. The decisions were made for
[PR #34](https://github.com/iimranahmed/OpenRAG/pull/34) and are recorded here afterwards.

## R1. Which versions

- **Decision**: `actions/checkout@v7` (was v4) and `actions/setup-python@v7` (was v5).
  Both declare `using: node24`. They are the only two actions in the repository.
- **Rationale**: the latest major versions, so the next forced update is furthest away.
- **Alternatives considered**: the first majors on Node 24 (`checkout@v5`,
  `setup-python@v6`): also fix the warning, but are already behind.

## R2. Breaking changes in the skipped versions

- **Decision**: no other workflow change is needed.

| Change | Why it doesn't affect this workflow |
|---|---|
| Runner v2.327.1 or newer required (`checkout` v5, `setup-python` v6) | GitHub-hosted runners (`ubuntu-latest`) |
| Credentials kept in a separate file (`checkout` v6) | No step uses git credentials after checkout |
| Fork pull requests blocked for `pull_request_target` and `workflow_run` (`checkout` v7) | Triggers are `push` and `pull_request` |
| `pip-install` input removed (`setup-python` v7) | Only `python-version` is set |

## R3. How to pin

- **Decision**: major version tags (`@v7`), as before.
- **Rationale**: keeps the project's existing practice; fixes arrive without a change here.
- **Alternatives considered**: full commit hashes: safer against a hijacked tag, but need
  a tool to keep them current. Out of scope (spec Assumptions).

## R4. How to test

- **Decision**: the pull request's own CI run is the test: all jobs pass, with no runtime
  deprecation warning among their annotations.
- **Rationale**: the warning only exists on GitHub's runners. A test that checks version
  strings in the workflow file would only repeat the change.

## R5. Recording the decision

- **Decision**: no ADR. This is routine upkeep, not a project-wide design decision.
