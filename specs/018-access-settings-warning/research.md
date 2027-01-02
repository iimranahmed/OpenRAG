# Research: Warn When a Source's Settings Haven't Been Applied by a Sync Yet

## R1. What "applied" means (FR-001)

- **Decision**: A source's settings are applied when its stored `SyncState.settings`
  equals `source_settings(source)` for the current configuration. One helper,
  `settings_applied(source, state)` in `worker/pipeline.py`, next to `source_settings`;
  the sync endpoint uses the same helper to decide whether to continue from the stored
  cursor, so "applied" and "the next sync is incremental" can never disagree.
- **Rationale**: spec 006 already stores this fingerprint with every successful sync
  (review of #36) and it covers exactly what decides how content was indexed: type,
  options, access, `INDEXING_VERSION`, and, with PR #51, the sync account. No new data.
- **Alternatives considered**:
  - *A separate access-only fingerprint*: would need a new column on the existing state
    table, i.e. an in-place migration (Principle IV forbids it), or parsing the opaque
    cursor (files' `|access=` tag; git and Jira have none). And a changed `include` or
    account also leaves the index out of step with the configuration.
  - *Comparing the indexed chunks' ACLs with the configured access*: a scan of the chunk
    table at every start, per source; only works for configured access; more code.

## R2. No recorded sync counts as not applied

- **Decision**: No state row, or a row with `settings = NULL`, is "not applied", with its
  own wording ("no sync recorded").
- **Rationale**: this is the issue's starting case. An index upgraded from before spec
  006 has chunks but an empty state table, so content indexed with old settings exists
  and nothing else would flag it. Checking whether chunks exist for the source would make
  the message more precise, but it needs a new store query on every start for little
  gain: the fix (sync) is the same.
- **Alternatives considered**: checking for existing chunks (above); treating no state as
  applied (misses the upgrade case).

## R3. Where the startup check runs (FR-002, FR-006)

- **Decision**: In the app's `lifespan`, right after the writers are opened and before
  the app serves requests: read `sync_state.all()` once and log one `WARNING` per
  not-applied configured source, on logger `openrag.api.app`. The loop lives in
  `worker/pipeline.py` as `unapplied_sources(sources, states)` (pure; returns the
  sources with their stored state) so it is unit-tested without an app; `lifespan`
  only formats and logs.
- **Rationale**: the Postgres state store is only usable after `open()`; `lifespan` is
  where that happens (ADR 0006: built from config at startup, never at import). Reading
  state takes no lock, so a sync running on another instance neither blocks nor is
  blocked (spec edge case). If reading fails, startup fails with that error, like
  `open()` itself (Principle V: no silent fallback); in practice `open()` has just
  succeeded against the same database.
- **Alternatives considered**: a CLI command (`openrag check`): the operator has to know
  to run it; the issue asks for something that can't be missed. A background task after
  startup: the warning could come after the "ready" log line and tests get racy.

## R4. Wording (FR-002, FR-005)

- **Decision**: two messages, no fingerprint and no access values:
  - changed: `Source 'ledger': settings (including access) changed since its last sync
    at 2027-01-02T10:15:02+00:00; content indexed before may still have the old access.
    Sync it: POST /v1/sources/ledger/sync`
  - none recorded: `Source 'ledger': no sync is recorded for it; content indexed earlier
    (e.g. by an older version) may not reflect its current settings (including access).
    Sync it: POST /v1/sources/ledger/sync`
  - "(including access)" / "the old access" only for sources with configured access
    (`source.access` set); others say "settings" / "the old settings".
- **Rationale**: says what, why it matters, and the fix (Principle V, spec 004 style).
  The fingerprint means nothing to an operator and hashes access lists.

## R5. The listing (FR-004, FR-005)

- **Decision**: `SourceInfo` gains `settings_applied: bool`, computed per request from the
  state already read for `last_sync` (no extra query).
- **Rationale**: read per request, so a sync on any instance shows up immediately
  (US2.5). A boolean is enough: `last_sync: null` already says "never synced". Named
  `settings_applied`, not `access_applied` (issue's example), because it also turns false
  for non-access changes (pending decision 2 in the spec).
- **Alternatives considered**: `access_applied` (misleading for `include` changes); a
  three-value status (duplicates `last_sync`).

## R6. No automatic sync, no hiding (spec pending decisions 1 and 3)

- **Decision**: report only.
- **Rationale**: Principle IV (no data changes at startup), ADR 0005, cost of embedding
  on every instance's start, and cross-instance coordination. Hiding not-applied sources
  from search changes retrieval semantics and needs its own spec.

## R7. Composition with open PRs

- **PR #52 (spec 017)**: `GET /v1/sources` gets an `admin_caller` dependency. This feature
  only adds a field to `SourceInfo` and a computed value in the loop body; the merge is a
  textual one in `list_sources`. The startup log needs no caller. No change of design.
- **PR #51 (spec 016)**: `source_settings` adds the sync account (`auth` account keys).
  `settings_applied` calls `source_settings`, so an account change is reported with no
  change here. Side effect to expect: after #51, a files/git source with `auth.type`
  set gets a new fingerprint, so it is reported once until synced; that is correct.
- Whichever lands second resolves the conflict; tests of this feature use the existing
  test helpers (`files_source`, `pg_app`), which both PRs keep.

## R8. No ADR

- **Decision**: no new ADR. This adds a log line and a derived field on top of ADR
  0011's fingerprint; it decides no store, protocol, schema or security model. README's
  upgrade notes and the sources API table are updated instead.
