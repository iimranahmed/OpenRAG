# Research: A Search Page Served by the API

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-30

Facts checked on `main` (d4d479d). No `NEEDS CLARIFICATION` items: scope is the first
slice named in the feature breakdown ("search page (first; possibly served by the API)").

## R1. Where the page lives (FR-001, FR-006)

**Decision**: `GET /` in `api/app.py` returns `HTMLResponse` built from a constant
string in a new `src/openrag/api/search_page.py` (no template engine, no static files,
no new dependency). `/v1/*`, `/docs` and the OpenAPI schema are untouched.

**Rationale**: FastAPI is already there and serving HTML from it adds no dependency or
build step; the page is one file with a form and a script.

**Alternatives considered**: a Next.js app under `web/` (the full #12 — build tooling,
Node, a second server); out of scope for a first slice.

## R2. How the page searches (FR-002, FR-003)

**Decision**: the page's inline script reads the query and two identity fields (user,
groups), then `fetch('/v1/search', {method: 'POST', headers: {'Content-Type':
'application/json', 'X-OpenRAG-User': user, 'X-OpenRAG-Groups': groups}, body:
JSON.stringify({query, top_k: 10})})` and renders the returned `ScoredChunk[]`:
title (metadata title or breadcrumb or document_id), snippet, score, link (`url`).

**Identity headers only when non-empty**: empty fields send no header, so the API
treats the caller as `anonymous` (public only) — the same rule as a curl call.

## R3. Safe rendering (FR-004, SC-004)

**Decision**: results are built with DOM APIs (`createElement` + `textContent`), never
`innerHTML` with chunk content or a title, so HTML in indexed content (or a
source-supplied title) is shown as text and cannot run. Links: the `url` is set as an
`href` only when it parses as `file:`/`http:`/`https:`.

**Rationale**: Principle I & basic XSS hygiene — content is untrusted data.

## R4. Empty and error states (FR-005)

- `results.length === 0` → a "No results" message.
- HTTP error or network failure → an error line with the status/text; never a blank
  page and never "No results" for an error.
- The page works without a build step; if JS is disabled, a `<noscript>` note says
  search needs JavaScript.

## R5. Tests (FR-007)

- `tests/test_api.py`: `GET /` → 200, `text/html`, contains the form (`<form`, input,
  button) and the script calls `/v1/search`; contains `X-OpenRAG-User` and
  `X-OpenRAG-Groups`; does not use `innerHTML` on content; existing routes still 200
  and the OpenAPI schema is unchanged (`/v1/search` still POST).
- The page's script is plain text in the response; no browser test in this slice
  (documented in quickstart: manual check in a browser).
