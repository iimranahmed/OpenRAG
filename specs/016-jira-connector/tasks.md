---

description: "Task list for the Jira connector with permission mirroring"
---

# Tasks: Jira Connector with Permission Mirroring

**Input**: Design documents from `/specs/016-jira-connector/`

**Prerequisites**: [plan.md](plan.md), [spec.md](spec.md), [research.md](research.md), [data-model.md](data-model.md), [contracts/](contracts/)

**Tests**: MANDATORY (constitution Principle III). Each story's tests are written first
and must fail before its implementation. Stories touching ACLs include tests proving
hidden content stays hidden (Principle I); store-level enforcement is tested against
real pgvector.

**Organization**: by user story (spec.md priorities). US1 and US2 are both P1; US1 is
the MVP and fails closed on everything US2 handles (issues with a security level and
restricted comments are not indexed in US1).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1–US4 from spec.md

---

## Phase 1: Setup

**Purpose**: module layout only; no behaviour.

- [X] T001 Create package skeletons `src/openrag/connectors/atlassian/__init__.py` and `src/openrag/connectors/jira/__init__.py` (move the stub from `src/openrag/connectors/jira.py` into the package, delete `jira.py`, keep `@register(SourceType.JIRA)` and the import in `src/openrag/connectors/__init__.py` working); run the existing suite to confirm nothing changed
- [X] T002 [P] Create the simulated Jira skeleton `tests/fake_jira.py`: an in-memory model (sites, projects with `style`, issues, comments, users with optional email, groups, roles, permission schemes, security schemes) served through `httpx.MockTransport`, with a request log and injectable error responses; endpoints are added by later tasks

---

## Phase 2: Foundational (blocking prerequisites)

**Purpose**: config, shared Atlassian client, access terms. No story can start before this.

### Tests (write first)

- [X] T003 [P] Config validation tests in `tests/test_config.py`: valid Jira source loads; each error row in `contracts/config.md` raises a message naming the source; covers `data-model.md` JiraOptions.url (https, host only, trailing `/` stripped), JiraOptions.projects (non-empty, key pattern, no duplicates), JiraOptions.logged_in_group (optional, non-empty when set), JiraAuth.type (`api_token` only), JiraAuth.email (contains `@`), JiraAuth.secret_ref (env-var-name pattern); unknown keys rejected; `access` still rejected
- [X] T004 [P] `SourceUnavailable` keeps a string location unchanged (`https://x.atlassian.net` not mangled) and still accepts `Path`, in `tests/test_connectors.py`
- [X] T005 [P] AtlassianClient tests in `tests/test_atlassian_client.py`: Basic auth header built from email + token; `nextPageToken` paging and `startAt` paging helpers; 429 with `Retry-After` and 5xx retried up to 5 attempts with an injected sleep (no real waiting); exhausted retries raise a typed error carrying the status; the token never appears in exception text or captured logs
- [X] T006 [P] ADF converter tests in `tests/test_atlassian_adf.py`: paragraphs, headings, bullet/ordered lists, code blocks, tables, mentions, links, hard breaks, unknown node types keep their text, empty/None input → ""
- [X] T007 [P] Identity tests in `tests/test_atlassian_identity.py`: account ids → emails via bulk lookup (batches of 200, cached), hidden/empty email → None and counted, emails lower-cased; group members fetched once per group (paged, inactive users excluded)
- [X] T008 [P] Access-term tests in `tests/test_jira_access.py`: holder resolution per the `data-model.md` Holder resolution rules for every holder type in research R3 (incl. `applicationRole` with/without parameter, with/without `logged_in_group`, unknown types → UNRESOLVED, hidden-email user → empty); `to_acl()` per `data-model.md` IssueAccess ACL conversion (ANYONE → public, LOGGED_IN → logged_in_group, users, groups); an empty set gives an ACL that allows no one

### Implementation

- [X] T009 Implement `JiraOptions`/`JiraAuth` pydantic models (`extra="forbid"`) and validate them in `SourceConfig`'s after-validator for `type: jira` in `src/openrag/core/config.py`, enforcing `data-model.md` JiraOptions.url, JiraOptions.projects, JiraOptions.logged_in_group, JiraAuth.type, JiraAuth.email, JiraAuth.secret_ref, with the messages in `contracts/config.md` (makes T003 pass)
- [X] T010 [P] Widen `SourceUnavailable` location to `Path | str`, stored as given, in `src/openrag/connectors/errors.py` (T004)
- [X] T011 [P] Add `"permission_unresolved"` to `SkippedFile.reason` in `src/openrag/core/models.py` per `data-model.md` SkippedItem (reason values) and update the API/CLI typing that mirrors it, if any
- [X] T012 Implement `AtlassianClient` in `src/openrag/connectors/atlassian/client.py`: one `httpx.AsyncClient` per sync (30 s timeout, injectable transport and sleep), Basic auth, retries per research R7, `get_json`, `paginate_token`, `paginate_start_at`; no request/response logging of headers (T005)
- [X] T013 [P] Implement ADF → text in `src/openrag/connectors/atlassian/adf.py` (T006)
- [X] T014 [P] Implement `IdentityResolver` in `src/openrag/connectors/atlassian/identity.py` using `GET /rest/api/3/user/bulk` and `GET /rest/api/3/group/member` (research R4, R5), with per-sync caches and a hidden-email counter (T007)
- [X] T015 Implement `AccessTerm`, `AccessSet`, `UNRESOLVED`, holder resolution and `to_acl()` in `src/openrag/connectors/jira/access.py` per `data-model.md` AccessTerm and Holder resolution (T008)
- [X] T016 Extend `tests/fake_jira.py` with `/myself`, `/mypermissions`, `/project/{key}`, `/search/jql` (token paging, `fields`, JQL `project in (...)`, `updated >=` in the account time zone, `ORDER BY updated ASC, key ASC`), `/issue/{id}/comment` (startAt paging), `/user/bulk`, `/group/member`, `/project/{key}/permissionscheme`, `/permissionscheme/{id}/permission`, `/project/{key}/role/{id}`

**Checkpoint**: `make lint typecheck test` green; config, client, identity and access terms work on their own.

---

## Phase 3: User Story 1 - Search Jira issues as yourself (Priority: P1) 🎯 MVP

**Goal**: sync company-managed projects; issues (fields, description, unrestricted comments, link metadata) searchable with links back to Jira; access = project browse grants.

**Independent Test**: spec US1: two projects (one `payments`-only, one open to the configured logged-in group); member sees both, outsider sees only the open one, in every retrieval mode and `/v1/query`.

### Tests (write first)

- [X] T017 [P] [US1] Document tests in `tests/test_jira_connector.py`: issue → Document per `data-model.md` Issue document (id `<source>:<issue id>`, title `<KEY>: <summary>`, url `/browse/<KEY>`, field header, description text, comments without `visibility` appended, metadata incl. `links`/`parent`/`subtasks`/`attachments` names, linked issues' text not copied, `updated_at`)
- [X] T018 [P] [US1] Fetch tests in `tests/test_jira_connector.py`: all pages of `/search/jql` read; comments beyond the embedded page fetched; empty project → 0 documents, no error; issues with a `security` level and comments with `visibility` are **not** indexed in this story (fail closed until US2): they are reported as `permission_unresolved` and yielded as `data-model.md` Withdrawal documents
- [X] T019 [P] [US1] Browse-permission tests in `tests/test_jira_permissions.py`: grants to group, user, projectRole (users + groups), projectLead, reporter, assignee, user/group custom fields, `anyone` (→ public), `applicationRole` (→ logged_in_group); unresolved browse grant skips the whole project (one `permission_unresolved` entry, path = project key) while other projects sync, and every issue of that project indexed by an earlier sync is withdrawn (FR-009a); hidden-email user grant dropped and logged with a count
- [X] T020 [P] [US1] API-level permission test in `tests/test_jira_permissions.py` (memory stores, fake Jira transport injected): outsider gets no `payments`-only content from `/v1/search` and `/v1/query` (FakeLLM prompt checked), member gets it, citations link to `/browse/<KEY>`
- [X] T021 [P] [US1] pgvector integration test in `tests/test_pgvector.py`: sync a fake Jira source into pgvector + Postgres FTS; outsider sees no restricted issue through vector, keyword and hybrid search; member does; a Withdrawal (empty content) removes an earlier indexed copy's chunks from both stores; drop the test table (and `_sync_state` table if present) in cleanup

### Implementation

- [X] T022 [US1] Implement project browse resolution in `src/openrag/connectors/jira/permissions.py`: scheme lookup, `BROWSE_PROJECTS` grants, role actors, per-issue holder evaluation using `access.py`; project-level UNRESOLVED → project skipped (research R3)
- [X] T023 [P] [US1] Implement issue/comment → `Document` in `src/openrag/connectors/jira/documents.py` per `data-model.md` Issue document, using `adf.py`
- [X] T024 [US1] Implement `JiraConnector.fetch()` full sync in `src/openrag/connectors/jira/__init__.py`: build client from `data-model.md` JiraAuth.secret_ref token and JiraOptions.url, resolve permissions for every project in JiraOptions.projects **before yielding**, page `/search/jql` with the research R2 field list, fetch extra comment pages, skip security-level issues and `visibility` comments (until US2), collect `skipped()` per `data-model.md` SkippedItem, yield `data-model.md` Withdrawal documents for skipped or no-one issues and for every issue of a skipped project (paging `fields=id`), log the hidden-email count (contracts/sync.md Log)
- [X] T025 [US1] Wire the fake transport into tests via a connector/client factory hook (no test-only branches in production code paths), and make T017–T021 pass

**Checkpoint**: US1 independently demoable: Jira sources sync and search with correct project-level access; restricted items are withheld and reported.

---

## Phase 4: User Story 2 - Restricted issues and comments stay restricted (Priority: P1)

**Goal**: index issues with security levels and restricted comments with exactly Jira's access (intersection rule).

**Independent Test**: spec US2: PAY-7 under level `security`, a PAY-12 comment restricted to role `Developers`; members and non-members of each see exactly what Jira shows.

### Tests (write first)

- [X] T026 [P] [US2] Intersection tests in `tests/test_jira_access.py`: every rule in `data-model.md` Intersection rule (ANYONE/LOGGED_IN neutrality, common terms, user∈group, group∩group → common members as users, hidden emails dropped), plus a property test over generated sets and principals asserting `allowed(intersect(A,B)) ⇒ allowed(A) ∧ allowed(B)`
- [X] T027 [P] [US2] Security-level tests in `tests/test_jira_permissions.py`: level members (group, user, role, reporter, assignee, applicationRole) intersected with browse; unresolved level member → that issue skipped by key and withdrawn; a level that leaves no one → issue withdrawn, not reported; an issue indexed by an earlier sync whose access becomes unresolved or empty is removed from search (FR-009a)
- [X] T028 [P] [US2] Restricted-comment tests in `tests/test_jira_connector.py`: comment with narrower access → separate document per `data-model.md` Restricted comment document (id, url `focusedCommentId`, metadata) and not in the issue document; comment whose visibility equals the issue's access stays in the issue document; unresolvable visibility or no one → comment skipped (`<KEY> comment <id>`) and its comment document withdrawn, issue still indexed
- [X] T029 [P] [US2] Leak tests at API level (`tests/test_jira_permissions.py`) and on pgvector (`tests/test_pgvector.py`): `alice` (payments, not security) never gets PAY-7 or the restricted comment via vector, keyword, hybrid or `/v1/query`; `carol` (security + payments) gets PAY-7; a Developers member gets the comment
- [X] T030 [US2] Extend `tests/fake_jira.py` with `/project/{key}/issuesecuritylevelscheme` and `/issuesecurityschemes/level/member` (paged)

### Implementation

- [X] T031 [US2] Implement `intersect()` in `src/openrag/connectors/jira/access.py` per `data-model.md` Intersection rule, using `IdentityResolver` for group members
- [X] T032 [US2] Add security scheme/level member resolution to `src/openrag/connectors/jira/permissions.py` and compute `data-model.md` IssueAccess
- [X] T033 [US2] Index security-level issues and restricted comments in `src/openrag/connectors/jira/__init__.py` and `documents.py` (remove the US1 withholding), reporting unresolved items per `data-model.md` SkippedItem

**Checkpoint**: US1 + US2 deliver the full permission model.

---

## Phase 5: User Story 3 - Keep the index current (Priority: P2)

**Goal**: incremental syncs by `updated`; permission changes trigger a full re-index; failures keep the cursor.

**Independent Test**: spec US3: edit one issue, comment on another → only those two re-indexed; change a browse grant → whole source re-indexed with new access.

### Tests (write first)

- [X] T034 [P] [US3] Cursor tests in `tests/test_jira_connector.py` per `data-model.md` Cursor and PermissionFingerprint: format `<ISO UTC>|perm=<sha256>|exp=<base64url group ids>` with `data-model.md` ExpandedGroupSet (E) union after incremental syncs and reset after full syncs; JQL uses `updated >= cursor − 5 min` formatted in the account's time zone; unparseable cursor → full sync; empty source cursor; `cursor()` is `None` until `fetch()` completes
- [X] T035 [P] [US3] Incremental tests in `tests/test_jira_connector.py`: second sync fetches only changed issues (request log); new comment bumps the issue; `full=true` (since=None) fetches all; fingerprint changes (grant removed, user removed from role, level member changed, membership changed for a group expanded only for a restricted comment in an earlier sync (E carried in the cursor), `logged_in_group` changed, project list changed) → full re-index and search reflects new access (SC-003)
- [X] T036 [P] [US3] Failure test in `tests/test_api.py` or `tests/test_jira_connector.py`: a sync failing mid-way (retries exhausted) returns 409 per `contracts/sync.md`, stored cursor unchanged, next sync re-fetches the range; re-indexing an issue twice leaves one copy

### Implementation

- [X] T037 [US3] Implement the permission fingerprint over the cursor's E at sync start and over the new E at sync end in `src/openrag/connectors/jira/permissions.py` per `data-model.md` PermissionFingerprint and ExpandedGroupSet (E); record every group `intersect()` expands
- [X] T038 [US3] Implement cursor parsing/formatting, the JQL `updated` clause in the account time zone with the 5-minute overlap, and fingerprint-triggered full syncs in `src/openrag/connectors/jira/__init__.py` per `data-model.md` Cursor

**Checkpoint**: syncs are incremental and permission changes reach the index.

---

## Phase 6: User Story 4 - Clear errors when misconfigured (Priority: P3)

**Goal**: every whole-source problem fails with a 409 naming the source and the fix, before anything is written.

**Independent Test**: spec US4: bad token, unreachable URL, unknown project → 409 each, index unchanged.

### Tests (write first)

- [X] T039 [P] [US4] Error tests in `tests/test_jira_connector.py` and `tests/test_api.py`: each row of `contracts/sync.md` Whole-source errors (token variable unset per `data-model.md` JiraAuth.secret_ref, unreachable, 401/403 naming JiraAuth.email, missing ADMINISTER, unknown/unbrowsable project, team-managed project) → `SourceUnavailable` / 409 with the documented detail, zero documents written, cursor unchanged; CLI exit status 1 (`tests/test_cli.py`)
- [X] T040 [P] [US4] Secret-hygiene test in `tests/test_jira_connector.py`: with a known token value, no log record, exception text, sync result or document contains it

### Implementation

- [X] T041 [US4] Implement start-of-sync checks (`/myself`, `/mypermissions` per project, `/project/{key}` style) and error messages in `src/openrag/connectors/jira/__init__.py` per research R1, R8 and `contracts/sync.md`
- [X] T042 [US4] Map the client's retries-exhausted error to `SourceUnavailable` with the documented detail in `src/openrag/connectors/jira/__init__.py`

**Checkpoint**: all four stories complete.

---

## Phase 7: Polish & cross-cutting

- [X] T043 [P] Write `docs/adr/0013-mirror-source-permission-models.md` (research R3–R5: intersection rule, identity by email, fail closed on unresolved grants, ADMINISTER requirement) and add its row to `docs/adr/README.md`; renumber if 0013 is taken at merge
- [X] T044 [P] Update `docs/connectors/writing-a-connector.md`: mid-sync failures may raise `SourceUnavailable` after documents were written (research R7); shared helpers in `connectors/atlassian/`; mirroring a source permission model (link ADR 0013)
- [X] T045 [P] Update `README.md` (Jira row in "What works today": Cloud, company-managed projects, permission mirroring; limits: deletions via #6, attachments via #9, team-managed and Data Center not yet; config example per `contracts/config.md`) and `openrag.yaml.example` (uncomment-ready Jira block with `auth.email`, `secret_ref`, `logged_in_group`)
- [X] T046 [P] Update `docs/feature-breakdown.md` (#7 done, ADR 0013) and add the spec 002 sync-result contract note that `reason` may be `permission_unresolved` in `specs/002-skip-binary-files/contracts/sync-result.md`
- [X] T047 Run `make lint typecheck test` and `make test-integration` three times in a row; confirm no leftover test tables; walk through `quickstart.md` section 1
- [X] T048 Open follow-up issues: team-managed projects (#47), Jira Data Center (#48), webhooks for near-real-time sync (#49); also scheduled full syncs (#50)

---

## Dependencies & Execution Order

- **Setup (T001–T002)** → **Foundational (T003–T016)** → stories.
- **US1 (T017–T025)** needs Foundational. **US2 (T026–T033)** needs US1's connector
  (T024) and replaces its withholding. **US3 (T034–T038)** needs US1; its fingerprint
  covers security levels, so finish US2 first or extend T037 when US2 lands.
  **US4 (T039–T042)** needs only Foundational + T024 and can run beside US2/US3.
- Within each story: tests first (they must fail), then implementation.
- Polish after the stories it documents.

## Parallel Examples

- Foundational tests T003–T008 together (different files); then T010, T011, T013, T014 together.
- US1 tests T017–T021 together; T023 beside T022.
- US2 tests T026–T029 together.
- US4 (T039–T042) beside US3 (T034–T038).
- Polish T043–T046 together.

## Implementation Strategy

1. **MVP = Setup + Foundational + US1**: Jira search with project-level access, failing
   closed on security levels and restricted comments (they are reported, not indexed).
2. **US2** next (same priority): completes the permission model; ship US1+US2 together
   if one PR is preferred.
3. **US3** for efficient, permission-current syncs; **US4** for operator experience.
4. Each checkpoint: lint, mypy, unit tests, and pgvector integration tests green.
