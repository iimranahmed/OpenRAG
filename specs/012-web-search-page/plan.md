# Implementation Plan: A Search Page Served by the API

**Branch**: `012-web-search-page` | **Date**: 2026-12-30 | **Spec**: [spec.md](./spec.md) | **Issue**: [#12](https://github.com/iimranahmed/OpenRAG/issues/12)

## Summary

Add `GET /` to the API returning a small self-contained HTML page (form + inline
script) that calls `POST /v1/search` with the dev identity headers and renders results
as text. No new dependency, no build step, no API change. First slice of #12.

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: existing (FastAPI `HTMLResponse`); no new dependencies

**Storage**: none

**Testing**: pytest with FastAPI's TestClient — status, content type, HTML features
(form, script, endpoint call, safe rendering)

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package

**Performance Goals**: a static string; no work per request

**Constraints**: `/v1/*`, `/docs`, the OpenAPI schema unchanged; content rendered as
text (no innerHTML); empty and error states explicit; dev identity only (documented)

**Scale/Scope**: `api/search_page.py` (new), `api/app.py` (one route), tests, README

## Constitution Check

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | The page only calls `/v1/search` with the caller's identity headers; no client-side filtering, no privileged endpoint; content rendered as text. | ✅ |
| II. Source-Aware, Pluggable Components | UI calls the existing generic endpoint; no connector/store change. | ✅ |
| III. Test-First, Against Real Dependencies | Tests first with the real FastAPI app (TestClient). | ✅ |
| IV. Check-Only Startup | No schema or startup change. | ✅ |
| V. Simplicity and Honesty | One small HTML page, no framework; explicit empty and error states. | ✅ |
| Workflow | Feature-level; no ADR. PR is Part of #12 (first slice; chat/source-management/Next.js stay open). | ✅ |

**Gate result: PASS.** **Post-design re-check: PASS.**

## Project Structure

```text
src/openrag/api/search_page.py   # SEARCH_PAGE_HTML constant
src/openrag/api/app.py           # GET / -> HTMLResponse
tests/test_api.py                # page served; form; calls /v1/search; safe render
README.md                        # "the API's developer page" note -> mentions /
```

## Rollout

No configuration; the page is at `http://localhost:8000/` when the API runs.
