# Research: Configurable, Non-Public-by-Default Access for File and Git Sources

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-28

No `NEEDS CLARIFICATION` items remained in the Technical Context; the decisions below
settle the open design questions. Facts were checked against `main` (30e70ac/c126d85)
and the installed libraries (pydantic 2.14.4).

## R1. Where access settings live in the configuration

- **Decision**: a new optional `access` block on each source in `openrag.yaml`, next to
  `options`, with three keys: `public` (boolean), `users` (list), `groups` (list).
  Modelled as `AccessConfig` and added to `SourceConfig` as `access: AccessConfig | None`.
- **Rationale**: access is a property of the source as a whole (spec assumption: per
  source, not per path), so it sits beside `type`, `name`, `options`, `auth`, `sync`.
  The three keys mirror the existing `ACL` model one-to-one, so no new permission
  semantics are introduced (ADR 0002 stays the single rule).
- **Alternatives considered**: inside `options` (`options.acl`): `options` is
  connector-specific free-form data and is not validated, so mistakes would slip
  through. A global default ACL for all sources: reintroduces an implicit rule, which
  the spec's answer A rejects.

## R2. Where "missing access" is rejected (FR-004, FR-006)

- **Decision**: a model validator on `SourceConfig`. For `files` and `git` sources,
  `access` must be present and must grant someone (`public`, or a non-empty `users` or
  `groups`); otherwise construction fails with a message naming the source and showing
  the fix. `access` on any other source type is rejected ("permissions come from the
  source system"). `load_config()` therefore fails, so `create_app()` (API startup), the
  CLI `sources` command and any other entry point refuse to run.
- **Rationale**: validating in the model means no code path can build a files or git
  connector without access, including tests and the CLI, which is the strongest form of
  "permission-aware by default". Pydantic collects every failing source in one
  `ValidationError`, so the operator sees all offending sources at once (spec: "names
  each such source").
- **Alternatives considered**: checking in `create_app()` only: other entry points
  (CLI, future workers) could bypass it. Checking in the connector constructor: fails
  later (on first sync, not at startup), contradicting "refuse to start".

## R3. Validation details for the access block (edge cases)

- **Decision**: `AccessConfig` uses `extra="forbid"` (unknown keys such as `user:`
  are errors), `public: StrictBool` (only YAML `true`/`false`; `"yes"` or `1` are
  rejected), `users`/`groups` as sets of strings with surrounding whitespace stripped
  and empty strings rejected. Names stay case-sensitive. `public: true` together with
  lists is accepted (public wins, per spec).
- **Rationale**: verified with pydantic 2.14.4: a plain string for a list fails with
  `set_type`, unknown keys fail with `extra_forbidden`, but lax booleans accept `"yes"`,
  so `StrictBool` is needed for a security flag.
- **Alternatives considered**: lax booleans (rejected above); lowercasing names (would
  merge distinct identities; the identity source decides case).

## R4. Applying access to documents (FR-002)

- **Decision**: `FilesConnector` builds one `ACL` from `config.access` in its
  constructor and attaches it to every `Document`; `GitConnector` inherits this.
  The hard-coded `ACL(public=True)` is removed.
- **Rationale**: the chunker already copies `document.acl` to every chunk, and both
  stores (Postgres and in-memory) already filter on chunk ACLs, so no store or
  retrieval change is needed.

## R5. Making access changes apply to unchanged files (FR-007)

- **Decision**: include a fingerprint of the source's access settings in the connector's
  sync cursor, e.g. `1798368988.65|access=3f9a1c2b7d10`. On `fetch(since=...)`, if the
  cursor's fingerprint differs from the current one (or is absent, as in cursors from
  earlier versions), the connector ignores the timestamp and re-emits every file, so the
  pipeline re-upserts all chunks with the new ACL.
- **Rationale**: incremental sync only re-reads files whose modification time is newer
  than the cursor, so without this an access change would never reach unchanged files.
  Today cursors are held in memory and config changes need a restart, which happens to
  force a full sync; that stops being true once cursors are persisted (#5). Putting the
  fingerprint in the cursor keeps the fix inside the connector and works with any cursor
  store. The fingerprint is a short SHA-256 of the canonical (sorted) access settings.
- **Alternatives considered**: a store-level "update ACL for all chunks of a source"
  operation: faster (no re-embedding) but adds a new method to every store and a second
  code path that writes ACLs. Relying on restart-forces-full-sync: correct today, broken
  silently by #5. Documented cost: an access change re-embeds the source once.

## R6. Hidden content must not shrink visible results (FR-008)

- **Decision**: no new mechanism; prove the existing ones with a test. Keyword search
  filters in the SQL `WHERE` before `LIMIT`, and the in-memory stores pre-filter, so
  both are exact. Vector search uses HNSW, which applies the filter after the index scan;
  `PgVectorStore` already raises `hnsw.ef_search` (100) and enables iterative scans on
  pgvector ≥ 0.8 (Docker and CI use `pgvector/pgvector:pg16`, currently 0.8.x).
- **Test design**: many restricted chunks that are closer to the query than a few public
  chunks; an outsider asking for `top_k` = number of public chunks receives all of them.
- **Alternatives considered**: exact (non-index) scan for filtered queries: slower for
  everyone; revisit only if the test shows short pages.

## R7. CLI ad-hoc search and examples

- **Decision**: `openrag search --path DIR` builds its throwaway source with
  `access: {public: true}`. It indexes in memory, inside the process of the person who
  runs it, so nobody else can query it. `openrag.yaml.example` marks `local-docs`
  `public: true` (the repository's own docs) and shows a commented restricted git
  example. README gains an "Access control for sources" section and upgrade notes.
- **Rationale**: keeps the quick start working (SC-004) while making "public" an
  explicit, visible choice everywhere.

## R8. Recording the decision (constitution, ADRs)

- **Decision**: add ADR 0008 "Per-source access settings for sources without their own
  permissions; refuse to start when missing" (a security-model decision, required by
  Development Workflow step 3). Remove the "known deviation" note for #17 from
  Principle I (constitution 1.1.1, PATCH: no rule changes). Mark #17 fixed in
  `docs/feature-breakdown.md`. ADR 0002's consequence note gets a link to ADR 0008.
- **Rationale**: the constitution requires project-wide decisions from research to be
  recorded as ADRs in the same pull request.
