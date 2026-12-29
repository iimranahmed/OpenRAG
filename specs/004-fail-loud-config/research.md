# Research: Configuration and Source Mistakes Fail Loudly

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-29

No `NEEDS CLARIFICATION` items. Facts checked on `main` (80c3638).

## R1. Duplicate source names (#25; FR-001)

- **Decision**: a model validator on `OpenRAGConfig` that counts `sources[].name` and,
  if any name appears more than once, fails with one message listing every duplicated
  name (sorted), e.g. `Duplicate source names: docs, repo (each name must be unique)`.
  Exact, case-sensitive comparison.
- **Rationale**: validation in the model means every entry point (API, CLI, tests) refuses
  the config, like the access checks from spec 001. Names key cursors, endpoints and chunk
  ids, so uniqueness is required for correctness.

## R2. Explicit vs implicit configuration path (#21; FR-002, FR-003)

- **Decision**: `load_config(path=None)`:
  - `path` given by the caller → **explicit**.
  - `path` None → `Settings()`; the location is explicit iff `config` is in
    `Settings().model_fields_set` (set by `OPENRAG_CONFIG` in the environment or `.env`;
    verified with pydantic-settings), otherwise the implicit default `openrag.yaml`.
  - Explicit and not an existing file (missing, a directory) → `ConfigFileError` naming the
    path as given and as resolved. Implicit and missing → defaults (unchanged). Any existing
    file that can't be read (permission) → `ConfigFileError` (edge case: no silent defaults).
- The CLI `sources --config` option defaults to `None` (implicit) instead of
  `Path("openrag.yaml")`, so only a path the user typed counts as explicit.
- **Rationale**: matches the spec's definition of "explicit" without new settings.
- **Alternatives considered**: always fail when the file is missing: breaks the zero-config
  first run (`openrag search --path`, tests). A separate `--strict` flag: more surface for
  no gain.

## R3. Whole-source problems during sync (#28; FR-004..FR-009)

- **Decision**: new `SourceUnavailable(source, path, reason)` exception in
  `openrag/connectors/errors.py`, raised by connectors **before yielding any document**:
  - `FilesConnector.fetch()` first checks the root: must exist, be a directory, and be
    listable (`os.access(R_OK | X_OK)`; a `PermissionError` while listing also maps here).
  - `GitConnector._paths()`: missing/non-directory root → `SourceUnavailable` before running
    git; `git` not installed (`FileNotFoundError`) → `SourceUnavailable("Git is required …")`;
    `git ls-files` exiting non-zero (128: not a repository) → `SourceUnavailable` with git's
    one-line message.
  - Empty but valid folder/repository → 0 documents (FR-007).
- **API**: `/v1/sources/{name}/sync` catches `SourceUnavailable` → **409 Conflict** with
  `detail` naming the source, path and reason; cursors are only stored after success, and
  no document was yielded, so nothing indexed changes (FR-006).
- **CLI**: `openrag search --path DIR` checks the folder (via the same connector error) and
  exits with status 1 and the message (FR-008).
- **Rationale**: raising before the first yield guarantees nothing is written; one
  exception type keeps the API/CLI handling uniform and gives future connectors (Jira,
  Confluence) the same contract. Checking at sync time, not startup, allows late mounts
  (FR-009).
- **Status code**: 409 = the request is fine but the source's current state prevents it;
  the message says what to fix. Alternatives: 500 (reads as a bug), 422 (suggests a bad
  request body), 503 (suggests a transient outage).
- **Interaction with open PR #29** (skip binary/unreadable *files*): per-file problems are
  skipped and reported there; this feature covers the *whole source* failing. Both edit
  `files.py`; whichever merges second rebases (small, separate regions).

## R4. Documentation

- **Decision**: README (configuration notes: unique names, `OPENRAG_CONFIG` must exist,
  sync errors) and `docs/connectors/writing-a-connector.md` (raise `SourceUnavailable` for
  whole-source problems, before yielding). No ADR: no project-wide design change (an
  error convention inside the existing connector contract).
