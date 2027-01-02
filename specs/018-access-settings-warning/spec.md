# Feature Specification: Warn When a Source's Settings Haven't Been Applied by a Sync Yet

**Feature Branch**: `018-access-settings-warning`

**Created**: 2027-01-02

**Status**: Draft

**Input**: User description: "Issue #24 — Warn when a source's access settings haven't been applied by a sync yet. Access settings are applied to indexed content when a source is synced. After an upgrade, or after changing a source's `access` and restarting, content keeps its old visibility until someone triggers a sync. A source just restricted to `payments` can stay visible to everyone for an unbounded time, and nothing tells the operator. The operator must not be able to miss that a source's current access isn't in force yet: a startup warning per source, a field in GET /v1/sources, optionally syncing such sources automatically after startup. After an access change and restart, before any sync, the warning or flag is present; after a sync, it's gone."

**Tracking**: [#24](https://github.com/iimranahmed/OpenRAG/issues/24) · builds on [#5](https://github.com/iimranahmed/OpenRAG/issues/5) (spec 006, PR #36)

## Background

Access settings (ADR 0008) and other source settings reach the index only when the
source is synced. Until then, content already indexed keeps the visibility it was
indexed with. Changing `access` and restarting is within the constitution (Principle IV:
no data changes at startup, rebuild by re-sync), but it opens a window in which a source
just restricted to a group stays visible to everyone, and today nothing says so; only the
README upgrade notes mention it.

Spec 006 already records, with each source's last successful sync, a fingerprint of the
settings that sync was made with: the source's type, options and access, plus OpenRAG's
indexing version (and, once spec 016 lands, the account the source syncs as). Comparing
that with the current settings tells whether the index reflects the configuration.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - The operator sees which sources need a sync when OpenRAG starts (Priority: P1)

An operator restricts a source's access in the configuration and restarts OpenRAG. The
startup log says, for that source, that its settings changed since its last sync, that
content indexed before may still have the old access, and how to fix it (sync the
source). Sources whose last sync used the current settings produce no warning.

**Why this priority**: Startup is when the change takes effect and when the operator is
watching. This closes the "nothing tells the operator" gap on its own.

**Independent Test**: Sync a source, change its access, restart: the log has a warning
naming the source and the fix. Sync it, restart again: no warning for it.

**Acceptance Scenarios**:

1. **Given** a source synced with public access,
   **When** its access is changed to group `payments` and OpenRAG restarts, **Then** the
   startup log has one warning for that source that says its settings changed since the
   last sync, that content may still have the old access, and to sync it.
2. **Given** the same, **When** the source is synced successfully and OpenRAG restarts,
   **Then** there is no warning for it.
3. **Given** a source with no recorded sync (never synced, the index was rebuilt, or the
   index predates recorded sync state), **When** OpenRAG starts, **Then** the log has a
   warning for it that says no sync is recorded for it, that content indexed earlier (for
   example by an older version) may not reflect the current settings, and to sync it.
4. **Given** every source synced with its current settings, **When** OpenRAG starts,
   **Then** there are no such warnings.

---

### User Story 2 - The operator can check at any time whether each source's settings are in force (Priority: P1)

An operator (or a monitoring script) lists the sources and sees, for each, whether its
current settings have been applied by a sync. The answer changes as soon as a sync
succeeds, without a restart, on every instance sharing the index.

**Why this priority**: Logs scroll away and are per instance; the listing is what
monitoring and the operator check later. It is also the issue's test.

**Independent Test**: Change a source's access and restart: the listing says its
settings are not applied. Sync it: the listing says they are.

**Acceptance Scenarios**:

1. **Given** a source whose settings changed since its last sync, **When** sources are
   listed, **Then** it is shown as not applied, together with its last sync as today.
2. **Given** that source, **When** a sync of it succeeds, **Then** the next listing shows
   it as applied, with no restart.
3. **Given** a sync of it that fails, **When** sources are listed, **Then** it is still
   shown as not applied.
4. **Given** a source with no recorded sync, **When** sources are listed, **Then** it is
   shown as not applied.
5. **Given** two instances sharing one index, **When** one syncs the source, **Then** the
   other's listing shows it as applied too.

### Edge Cases

- **Only a non-access setting changed** (for example `include` or `path`): still
  reported. The index doesn't reflect the configuration either way (files newly excluded
  stay searchable until synced); the warning names settings in general and mentions
  access only for sources that have configured access.
- **OpenRAG upgrade that raises the indexing version**: every source is reported until
  synced, matching the README's "sync every source after upgrading".
- **Upgrade from a version without recorded sync state**: no sync is recorded, so every
  source is reported (US1 scenario 3). This is the case the issue starts from.
- **In-memory index**: content and state are both lost on restart, so every source is
  reported as not synced at each start, which is accurate.
- **Fresh install**: every source is reported as not synced until its first sync; the
  wording does not claim content is exposed.
- **Instances with different configurations sharing an index** (e.g. during a rolling
  deploy): each instance compares with its own configuration, so an instance can report
  a source another instance just synced with other settings. That is correct from its
  point of view.
- **A sync of the source is running at startup**: the report uses the last completed
  sync; it does not wait for or block on the running one.
- **Source whose connector isn't implemented yet** (e.g. `confluence`): it can't be
  synced, so it is reported as having no recorded sync at every start. That is true and
  it has no content; the warning wording makes no claim about exposure.
- **Source removed from the configuration**: not reported (only configured sources are
  checked); cleanup is #6.
- **Secrets and schedules** (`auth` secrets, `sync`): changing them is not reported, as
  they don't change what is indexed (spec 006 review of #36).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: A source's settings MUST count as *applied* exactly when its last
  successful sync recorded the same settings fingerprint the current configuration
  produces: the same comparison a sync already uses to decide whether to continue
  incrementally (spec 006). No recorded sync, or no recorded fingerprint, counts as not
  applied.
- **FR-002**: At startup, once the index is open, OpenRAG MUST log one warning per
  configured source whose settings are not applied. The warning MUST name the source,
  say whether no sync is recorded or the settings changed since the last sync (with that
  sync's time), say that content indexed earlier may still have other settings (for
  sources with configured access: other access), and name the fix: sync the source.
- **FR-003**: Sources whose settings are applied MUST NOT produce a warning at startup.
- **FR-004**: Each source listed by the sources listing MUST show whether its settings
  are applied, read at the time of the request, so a successful sync on any instance
  sharing the index is reflected without a restart.
- **FR-005**: The warning and the listing MUST NOT reveal the fingerprint, the access
  settings themselves, or any secret.
- **FR-006**: Startup MUST NOT change any indexed content or sync state because of this
  check (Principle IV), MUST NOT start syncs, and MUST NOT wait for running syncs.
- **FR-007**: Existing behaviour of syncing, searching and listing MUST otherwise stay
  unchanged: this feature only reports.
- **FR-008**: Automated tests MUST cover: access changed and restart before any sync
  (warning and flag present), after a successful sync (both gone), a failed sync (flag
  stays), no recorded sync, a non-access setting changed, and the flag seen by a second
  instance, against the real database where the index is durable.

### Key Entities

- **Settings fingerprint** (existing, spec 006): a hash of what a source's indexed content
  depends on; recorded with each successful sync.
- **Applied status** (new, derived, never stored): per configured source, whether the
  recorded fingerprint matches the current one.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In testing, 100% of sources whose access changed since their last sync are
  reported at startup and in the listing before they are synced.
- **SC-002**: 0 warnings and 0 "not applied" flags for sources synced with their current
  settings.
- **SC-003**: After a successful sync, the next listing (on any instance sharing the
  index) shows the source as applied, with no restart.
- **SC-004**: An operator can tell in one request which sources need a sync.

## Assumptions

- The check reuses the settings fingerprint spec 006 records; no new data is stored and
  existing tables are not changed.
- The listing is for operators; once spec 017 lands it is admin-only like the rest of it,
  so no extra protection is needed here.
- When spec 016 adds the sync account to the fingerprint, a changed account is reported
  the same way, with no change to this feature.
- Confirmed by the user (2027-01-02): Should OpenRAG sync not-applied sources automatically
  after startup? → chosen **no, report only** (alternatives: an opt-in setting that syncs
  them after startup; always sync them). Automatic syncs at startup change data, cost
  embedding calls on every instance, and need coordination between instances; it can be
  a follow-up issue.
- Confirmed by the user (2027-01-02): What should the listing show? → chosen **a yes/no
  "settings applied" field per source** (alternatives: an `access_applied` yes/no as the
  issue suggests, which would be misleading when only other settings changed; a status
  with three values: applied, settings changed, never synced). The reason is already
  visible: no last sync means never synced.
- Confirmed by the user (2027-01-02): Should content of a not-applied source be hidden from
  search until it is synced? → chosen **no, warn only** (alternatives: hide such sources
  from search and answers until synced, closing the exposure window at the cost of
  availability, and of hiding everything after an upgrade; refuse to start). The issue
  asks for a warning; hiding changes retrieval and deserves its own spec.
