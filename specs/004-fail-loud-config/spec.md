# Feature Specification: Configuration and Source Mistakes Fail Loudly

**Feature Branch**: `004-fail-loud-config`

**Created**: 2026-12-29

**Status**: Draft

**Input**: User description: "Bundled fix for issues #25, #21 and #28: configuration and source mistakes must fail loudly instead of silently. (#25) openrag.yaml accepts two sources with the same name; everything is keyed by name (sync cursors, the sync endpoint lookup, chunk ids "<name>:<path>"), so the second source is silently never indexed. Reject duplicate source names at config load, naming each duplicate. (#21) load_config() returns built-in defaults when the config file doesn't exist; that's fine for the implicit default openrag.yaml in the working directory, but when OPENRAG_CONFIG (or an explicit path) names a file that doesn't exist, the API starts empty with in-memory stores and no sources, so a typo goes unnoticed. Make an explicitly set but missing path a startup error naming the path. (#28) A files source whose path doesn't exist (or isn't a directory) syncs 0 documents with no error (Path.glob on a missing directory yields nothing), while a git source with a missing repository fails with an unhandled CalledProcessError (500 with a traceback). Both should fail the sync with a clear error naming the source and the path (a 4xx/5xx with a message, not a traceback). Constitution Principle V: failures are explicit. Short name: fail-loud-config."

**Tracking**: [#25](https://github.com/iimranahmed/OpenRAG/issues/25), [#21](https://github.com/iimranahmed/OpenRAG/issues/21), [#28](https://github.com/iimranahmed/OpenRAG/issues/28) · Constitution Principle V (failures are explicit)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Two sources with the same name are refused (Priority: P1)

An operator copies a source block in `openrag.yaml` and forgets to rename it, so two
sources share the name `docs`. OpenRAG refuses to start and says which name is used more
than once, instead of silently indexing only the first one.

**Why this priority**: Today the second source is never indexed and nothing says so; its
content simply never shows up in search or answers. That's the hardest kind of mistake to
notice (#25).

**Independent Test**: Configure two sources named `docs`; startup fails with an error
naming `docs`. Rename one; startup succeeds.

**Acceptance Scenarios**:

1. **Given** two sources named `docs`, **When** OpenRAG starts (API or command line),
   **Then** it refuses with an error naming `docs` as a duplicate.
2. **Given** several names that are each used more than once, **When** OpenRAG starts,
   **Then** one error lists every duplicated name.
3. **Given** all source names are unique, **When** OpenRAG starts, **Then** it starts as today.

---

### User Story 2 - A configuration file that was asked for but isn't there is an error (Priority: P1)

An operator points OpenRAG at `/etc/openrag/openrag.yml` but the file is actually named
`openrag.yaml`. OpenRAG refuses to start and names the path it couldn't find, instead of
starting with empty defaults (in-memory stores, no sources) that look like a working but
empty system.

**Why this priority**: A typo in the configuration path currently produces a running
system that has lost all its sources and storage settings, with no error (#21).

**Independent Test**: Set the configuration path to a file that doesn't exist; startup
fails naming that path. Without any explicit path and no `openrag.yaml` in the working
directory, startup still uses the defaults.

**Acceptance Scenarios**:

1. **Given** the configuration path is set explicitly (environment variable or command
   option) to a file that doesn't exist, **When** OpenRAG starts, **Then** it refuses with
   an error naming that path.
2. **Given** the explicit path names a directory, not a file, **When** OpenRAG starts,
   **Then** it refuses with an error naming the path.
3. **Given** no explicit path and no `openrag.yaml` in the working directory, **When**
   OpenRAG starts, **Then** it uses the built-in defaults as today.
4. **Given** an explicit path to an existing, valid file, **When** OpenRAG starts, **Then**
   it loads it as today.

---

### User Story 3 - Syncing a source whose folder or repository is missing reports it (Priority: P1)

An operator syncs a source whose folder was moved, mistyped, or not mounted into the
container. The sync fails with a clear message naming the source and the path, instead of
"succeeding" with 0 documents (folders) or failing with an internal error and stack trace
(repositories).

**Why this priority**: An empty result looks like a source with no content; an internal
error looks like a bug. Neither tells the operator what to fix (#28).

**Independent Test**: Sync a files source and a git source whose paths don't exist; both
syncs fail with a clear error naming the source and path, and nothing already indexed for
them changes.

**Acceptance Scenarios**:

1. **Given** a files source whose path doesn't exist, **When** it is synced, **Then** the
   sync fails with an error naming the source and the path.
2. **Given** a files source whose path is a file, not a folder, **When** it is synced,
   **Then** the sync fails with an error naming the source and the path.
3. **Given** a git source whose path doesn't exist or isn't a Git repository, **When** it
   is synced, **Then** the sync fails with an error naming the source and the path, and
   the response contains no stack trace.
4. **Given** a source whose folder exists but contains no matching files, **When** it is
   synced, **Then** it succeeds with 0 documents (an empty source is not an error).
5. **Given** a failed sync, **When** the operator looks at the source afterwards, **Then**
   its sync position is unchanged and content indexed earlier is untouched.
6. **Given** the command-line search with a folder that doesn't exist, **When** it runs,
   **Then** it exits with a clear error naming the folder.

### Edge Cases

- **Source names differing only in case** (`docs` and `Docs`) are different names and are
  allowed, as today.
- **Default path present but unreadable** (no permission): an error naming the path,
  rather than silently using defaults.
- **Explicit path given relative to the working directory**: resolved as today; the error
  shows the path as given and as resolved.
- **Folder exists but can't be read** (no permission): the sync fails with an error naming
  the source and path, not an empty result.
- **Git not installed** on the machine: syncing a git source fails with an error saying
  Git is required, naming the source.
- **Source paths are checked when syncing, not at startup**: a folder may be mounted after
  startup; startup must not fail because a source's folder isn't there yet.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Loading the configuration MUST fail when two or more sources share a name,
  with one error listing every duplicated name.
- **FR-002**: When the configuration path is set explicitly (environment variable or
  command option) and doesn't name an existing readable file, loading MUST fail with an
  error naming the path.
- **FR-003**: When no configuration path is set explicitly and the default file doesn't
  exist, the built-in defaults MUST be used as today.
- **FR-004**: Syncing a files source whose path is missing, isn't a folder, or can't be
  read MUST fail with an error naming the source and the path.
- **FR-005**: Syncing a git source whose path is missing or isn't a Git repository, or
  when Git isn't available, MUST fail with an error naming the source and the path (or
  the missing tool), without exposing internal stack traces to the caller.
- **FR-006**: A failed sync MUST NOT change the source's sync position or content
  already indexed for it.
- **FR-007**: A source whose folder exists but contains no matching files MUST still sync
  successfully with 0 documents.
- **FR-008**: The sync endpoint MUST report source problems as a clear error response
  with the message, distinct from successful syncs; the command line MUST exit with a
  non-zero status and the message.
- **FR-009**: Source paths MUST be checked when a source is synced, not when OpenRAG
  starts.
- **FR-010**: Automated tests MUST cover each failure above and the unchanged
  behaviour (implicit default config, empty folder).

### Key Entities

- **Configuration file location**: either explicit (set by the operator) or the implicit
  default (`openrag.yaml` in the working directory).
- **Source**: has a unique name (now enforced) and a path to sync from.
- **Sync result / error**: a successful sync reports counts; a failed one reports the
  source, the path and what is wrong.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of configurations with duplicate source names are refused at startup,
  with every duplicated name in the message.
- **SC-002**: 100% of explicitly set configuration paths that don't exist are refused at
  startup, naming the path; 0 such cases start with defaults.
- **SC-003**: 0 syncs of a missing or invalid source folder or repository report success,
  and 0 expose a stack trace to the caller.
- **SC-004**: An operator can tell from the error message alone which setting to fix,
  for every failure case in this spec.

## Assumptions

- "Explicit" means the operator set the location: the `OPENRAG_CONFIG` environment
  variable, or a command option such as `--config`. The command line's own default
  (`openrag.yaml`) counts as implicit.
- No new configuration is needed; this only changes behaviour on mistakes.
- Existing valid configurations are unaffected (no breaking change unless a configuration
  already had duplicate names, which never worked).
- Jira, Confluence and database sources are not implemented yet; their path/connection
  checks come with their connectors.
