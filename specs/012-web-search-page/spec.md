# Feature Specification: A Search Page Served by the API (first slice of #12)

**Feature Branch**: `012-web-search-page`

**Created**: 2026-12-30

**Status**: Draft

**Input**: User description: "Issue #12 — Web UI: chat and source management. Next.js UI for asking questions with citations, managing sources and watching sync status; web/ is a placeholder. The feature breakdown's own breakdown lists 'search page (first; possibly served by the API)'. This is the first slice: a search page served by the API."

**Tracking**: [#12](https://github.com/iimranahmed/OpenRAG/issues/12)

## Scope of this spec (first slice)

A single server-rendered search page at `GET /` on the API, using the existing
`/v1/search` endpoint from the browser with the dev identity headers. Next.js, chat
with citations, source management, sync status and real auth stay in #12 as later
slices.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A person can search the index from a browser (Priority: P1)

Someone opens `http://localhost:8000/` in a browser, types a question, and sees the
matching passages with their title and snippet — no curl or JSON. (A document link
appears once chunks carry a `url` metadata field, which arrives with #31; browsers
also block `file://` links from an http page, so files sources will show text only.)

**Why this priority**: it is the first usable face on the product; everything else in
#12 (chat, source management) builds on a page that can show results.

**Independent Test**: `GET /` returns HTML with a search form and a script that calls
`/v1/search`; the returned results render title, content snippet, score and link.

**Acceptance Scenarios**:

1. **Given** the API is running, **When** a browser opens `/`, **Then** an HTML page
   with a search box is served (200, `text/html`).
2. **Given** the page, **When** the user submits a question, **Then** the page calls
   `POST /v1/search` with the question and the identity fields (user, groups) and
   renders the returned chunks with title, snippet, score and link.
3. **Given** an empty result, **When** the search returns `[]`, **Then** the page says
   so plainly ("No results") — not a blank area.
4. **Given** a search error (e.g. 500), **When** the call fails, **Then** the page
   shows a clear error message rather than pretending there are no results.

### User Story 2 - The page respects the existing permission model (Priority: P1)

The page sends the identity headers and renders only what `/v1/search` returns. It has
no client-side filtering and no privileged endpoint: an outsider sees exactly what the
API gives them (ancillary to Principle I).

**Why this priority**: the UI must not weaken or bypass the ACL filter.

**Independent Test**: with a restricted source indexed, searching from the page with an
outsider's identity shows only public chunks.

### Edge Cases

- **No identity fields filled in**: the page sends no `X-OpenRAG-User`/`X-OpenRAG-Groups`
  headers, so the API treats the caller as `anonymous` (public content only).
- **HTML in chunk content**: content is rendered as text, never as raw HTML (avoid
  script injection from indexed content).
- **API not reachable**: the page is served by the API itself, so this only appears if
  the server dies mid-use; the script reports a fetch failure.
- **`GET /` vs existing routes**: `/v1/*` API routes and `/docs` are unchanged.
- **No JS**: the page shows a note that search needs JavaScript; no results.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `GET /` MUST return an HTML page (200, `text/html`) with a search form
  and a small inline script; no new dependency, no template engine.
- **FR-002**: Submitting the form MUST call `POST /v1/search` with `{query, top_k}` and
  send the identity headers from page fields (user, groups).
- **FR-003**: Results MUST be rendered with the chunk's document id, title/breadcrumb
  (if any), content snippet and score. A document link is shown when the chunk metadata
  carries a safe `url` (`http`/`https`/`file`); on `main` it does not yet (#31), so the
  link is optional rather than promised.
- **FR-004**: The page MUST render chunk content as text (no `innerHTML` of content) so
  indexed HTML cannot execute in the page.
- **FR-005**: An empty result MUST show "No results"; a failed request MUST show an
  error message, never a silent empty page.
- **FR-006**: `/v1/*` endpoints, `/docs` and the OpenAPI schema MUST be unchanged.
- **FR-007**: Tests MUST cover: `GET /` returns HTML with the form; the page's script
  calls `/v1/search` with the identity headers; the HTML escaping/text rendering of
  content; existing routes unchanged.

### Key Entities

- **Search page**: the HTML at `GET /` (new).
- **Identity fields on the page**: user and groups inputs that map to the dev-mode
  headers (documented as dev mode only).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: `GET /` returns 200 `text/html` containing the form.
- **SC-002**: The script posts to `/v1/search` and renders results (verified by a test
  inspecting the served HTML/script).
- **SC-003**: 0 API route/behaviour changes (existing tests pass unchanged).
- **SC-004**: Chunk content containing `<script>` is rendered as text, not executed.

## Assumptions

- Dev-mode identity is acceptable for this page (the API's identity headers are
  documented dev-only; real auth is #4).
- No framework: a hand-written inline HTML+JS page keeps the API dependency-free and
  small; a Next.js UI is a later slice.
- Chat with citations (`/v1/query`) and source management stay out of this slice.
