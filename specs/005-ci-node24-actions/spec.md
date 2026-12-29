# Feature Specification: Move CI Off the Deprecated Runtime

**Feature Branch**: `chore/ci-node24`

**Created**: 2026-12-29

**Status**: Draft

**Input**: User description: "13", i.e. [issue #13](https://github.com/iimranahmed/OpenRAG/issues/13): "Move CI actions off deprecated Node 20"

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Automated checks run without deprecation warnings (Priority: P1)

A contributor opens a pull request and looks at the automated checks. The results show
only what matters for the change. Today every run also warns that the steps that fetch
the code and set up the language use a deprecated runtime (Node 20).

**Why this priority**: This is the whole of issue #13. The hosting service already
overrides the runtime those steps were built for, so the project relies on a stopgap it
doesn't control. Repeated warnings also hide new ones that need attention.

**Independent Test**: Open a pull request with the change and read the check results: no
run shows a runtime deprecation warning.

**Acceptance Scenarios**:

1. **Given** a pull request with this change, **When** its checks finish, **Then** none
   of them shows a runtime deprecation warning.
2. **Given** the change is merged, **When** the checks run on the main branch, **Then**
   none of them shows a runtime deprecation warning.

---

### User Story 2 - The checks protect the project as before (Priority: P1)

A maintainer relies on the checks to decide whether a pull request can be merged. After
the update, the same checks run, on the same supported Python versions, and still block
a merge when one fails.

**Why this priority**: Quieter checks that verify less would be worse than the warnings.

**Independent Test**: Compare the checks before and after the change: the same names,
steps and Python versions, all passing.

**Acceptance Scenarios**:

1. **Given** a pull request with this change, **When** its checks run, **Then** the
   linting, formatting, type and test steps all run on every supported Python version,
   including the tests against a real database.
2. **Given** the merge rules on the main branch, **When** the change is merged, **Then**
   the required checks keep the same names, so the rules still apply unchanged.

### Edge Cases

- **A newer version changes behaviour the project uses**: the breaking changes in every
  major version skipped are reviewed before updating; anything that affects the project
  is handled in the same change.
- **A check fails after the update**: the pull request isn't merged until it passes; no
  check is removed or weakened to make it pass.
- **Another deprecated step is added later**: out of scope; it would show its own warning.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Every third-party step used by the automated checks MUST run on a runtime
  that its provider doesn't list as deprecated.
- **FR-002**: The checks MUST keep the same steps, supported Python versions and real
  database tests as before.
- **FR-003**: The names of the required checks MUST NOT change.
- **FR-004**: The project's behaviour, dependencies and supported Python versions MUST
  NOT change.
- **FR-005**: The feature breakdown MUST show issue #13 as done in the same pull request.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 0 runtime deprecation warnings appear across all check runs of the pull
  request (before: at least one per run on the main branch).
- **SC-002**: 100% of the existing checks still run and pass, on all 3 supported Python
  versions.
- **SC-003**: Contributors need to change nothing in how they work or set up the project.

## Assumptions

- The checks run on machines provided by the hosting service, which already support the
  newer runtime. Self-hosted machines are out of scope.
- The latest stable major version of each step is used, following the project's existing
  practice of tracking major versions. Pinning exact versions is out of scope.
- Automating future updates of these steps is out of scope.
- The constitution (Development Workflow, step 1) lets CI upkeep skip the spec, plan and
  tasks. This spec is written by choice, and the change itself was made first, in
  [PR #34](https://github.com/iimranahmed/OpenRAG/pull/34).
- The checks on the pull request are the test for this change; no separate automated
  test is added.
