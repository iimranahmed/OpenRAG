---
description: "Task list for 012-web-search-page (issue #12, first slice)"
---

# Tasks: A Search Page Served by the API

**Input**: `specs/012-web-search-page/` ([plan](./plan.md), [spec](./spec.md), [research](./research.md), [data-model](./data-model.md), [quickstart](./quickstart.md))

**Tests**: MANDATORY (constitution, Principle III); written first and failing before
each implementation task.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency on unfinished tasks)
- **[Story]**: US1 (search from a browser), US2 (permissions unchanged)

---

## Phase 1: Setup

- [X] T001 On `012-web-search-page`, run `make lint typecheck test` and record a green baseline

---

## Phase 2: User Story 1 - A person can search the index from a browser (Priority: P1) 🎯

### Tests for User Story 1 (MANDATORY - write first) ⚠️

- [X] T002 [P] [US1] `tests/test_api.py`: `GET /` → 200 `text/html`; the HTML has a search form (`<form`, an input, a submit button); the script references `/v1/search`, `X-OpenRAG-User`, `X-OpenRAG-Groups`; it does not assign content via `innerHTML` (FR-001..FR-004, FR-007)
- [X] T003 [P] [US1] `tests/test_api.py`: existing `/v1/health`, `/v1/sources`, `/v1/search` and the OpenAPI schema are unchanged with the page present (FR-006)

### Implementation for User Story 1

- [X] T004 [US1] `src/openrag/api/search_page.py`: `SEARCH_PAGE_HTML` — form (query, user, groups), inline script that POSTs `/v1/search` with the identity headers, renders results with `textContent` (no innerHTML), shows "No results" and errors (research R1-R4)
- [X] T005 [US1] `src/openrag/api/app.py`: `GET /` returns `HTMLResponse(SEARCH_PAGE_HTML)`; no other route change (research R1). T002/T003 pass

---

## Phase 3: User Story 2 - The page respects the existing permission model (Priority: P1)

### Tests for User Story 2 (MANDATORY - write first) ⚠️

- [X] T006 [P] [US2] `tests/test_api.py`: the served page only uses `/v1/search` (no other endpoint, no client-side ACL logic); the existing API permission test (`test_restricted_source_through_the_api`) still passes unchanged — the page adds no path around the filter (FR-004)

### Implementation for User Story 2

- [X] T007 [US2] Confirm no code change expected (the page is a plain client of `/v1/search`); T006 passes

---

## Phase 4: Polish

- [X] T008 [P] README: note the page at `/` (dev-mode identity; point at `/docs` too)
- [X] T009 Final gate: `ruff check src tests`, `ruff format --check src tests`, `mypy src`, `pytest -q`; commit, open PR with `Part of #12` and "first slice" note

---

## Dependencies

T001 → T002/T003 → T004 → T005 → T006 → T007 → T008 → T009.
