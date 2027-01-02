# Implementation Plan: Warn When a Source's Settings Haven't Been Applied by a Sync Yet

**Branch**: `018-access-settings-warning` | **Date**: 2027-01-02 | **Spec**: [spec.md](./spec.md) | **Issue**: [#24](https://github.com/iimranahmed/OpenRAG/issues/24)

## Summary
Spec 006 stores, with each source's last successful sync, a fingerprint of the settings
it was made with. A source's settings are *applied* when that fingerprint equals the one
the current configuration produces (the comparison the sync endpoint already makes to
decide on an incremental sync, now one helper). At startup, after the index opens,
OpenRAG logs one warning per configured source that isn't applied, naming the fix.
`GET /v1/sources` gains `settings_applied: bool`, computed per request. Nothing is
stored, migrated, synced or hidden. See [research.md](./research.md).

## Technical Context
**Language/Version**: Python ≥ 3.11 · **Dependencies**: existing only · **Storage**:
none new; reads `<table>_sync_state` (spec 006) · **Testing**: pytest; unit tests for
the helpers, API tests against the in-memory index and real pgvector (restart = a new
app on the same table) · **Target Platform**: Linux server / Docker · **Project Type**:
web service + library · **Performance Goals**: one extra read of the state table at
startup; no extra query per listing · **Constraints**: no data or schema changes at
startup (Principle IV); no fingerprint or access values in logs or responses ·
**Scale/Scope**: `worker/pipeline.py`, `api/app.py`, tests, README.

## Constitution Check
| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware | Makes the exposure window after an access change visible; changes no filtering. Reveals no ACL values or fingerprints (FR-005). Tests prove a restricted source with a pending change is reported, and that reporting doesn't alter what search returns. | ✅ |
| II. Pluggable | Works on the `SyncStateStore` protocol only; same behaviour for in-memory and Postgres state (tests run against both). No per-source-type special cases beyond the wording for configured access. | ✅ |
| III. Test-First, real deps | Test tasks precede implementation; restart scenarios run against real pgvector. No timing-dependent tests. | ✅ |
| IV. Check-Only Startup | Startup only *reads* sync state and logs; it never writes, syncs or alters tables (FR-006). Automatic sync at startup deliberately left out (R6). | ✅ |
| V. Simplicity/Honesty | Reuses the existing fingerprint; one boolean field; warnings say what, why, and the fix; wording makes no exposure claim for never-synced sources. README updated. | ✅ |
| Workflow | No project-wide decision → no ADR (R8). | ✅ |

**Gate: PASS.** Post-design re-check: PASS (research R1–R8 add no violations).

## Project Structure

### Documentation (this feature)
```text
specs/018-access-settings-warning/
├── spec.md  plan.md  research.md  data-model.md  quickstart.md
├── contracts/sources-api.md
├── checklists/requirements.md
└── tasks.md            # /speckit-tasks
```

### Source Code (repository root)
```text
src/openrag/
├── worker/pipeline.py   # settings_applied(), unapplied_sources(), warning text
└── api/app.py           # lifespan: log warnings after open; SourceInfo.settings_applied;
                         # sync endpoint uses settings_applied() for `since`
tests/
├── test_pipeline_settings.py  # new: helper unit tests (applied, changed, none, NULL)
└── test_api.py                # startup warnings (caplog) and listing; memory + pgvector
README.md                      # upgrade notes, sources API table
```

**Structure Decision**: single project, existing layout; no new module in `src/`.

## Dependencies
- **PR #52 (spec 017)**: adds `admin_caller` to `GET /v1/sources`; textual merge only
  (R7). Tests calling the listing then need the admin headers its helpers provide.
- **PR #51 (spec 016)**: adds the sync account to `source_settings`; picked up with no
  change (R7).

## Complexity Tracking
None.
