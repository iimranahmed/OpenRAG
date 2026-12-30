# Feature Specification: Fetch a Document and Its Chunks (`GET /v1/documents/{id}`)

**Feature Branch**: `013-get-document`

**Created**: 2026-12-30

**Status**: Draft

**Input**: User description: "Issue gap — the README's API table lists `GET /v1/documents/{id}` (fetch a document and its chunks) but the endpoint does not exist; the feature breakdown marks it 'listed in the README, not implemented, none yet'. Implement it, permission-aware."

**Tracking**: no issue yet (feature breakdown F1.6, wall of listed-not-implemented endpoints)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - A caller can fetch a document they may see, with its chunks (Priority: P1)

Someone who can see a document (e.g. a link from a search result) fetches it by its
document id and gets its metadata and its chunks in position order.

**Why this priority**: the README already promises it; search results carry document
ids, so there is nothing to look one up with today.

**Independent Test**: index a public document, `GET /v1/documents/<id>` → 200 with
`id`, `metadata` (title/url/source if present in the chunks), and the chunks in order.

**Acceptance Scenarios**:

1. **Given** an indexed public document, **When** a caller requests it by id, **Then**
   the response has the document id and its chunks ordered by position.
2. **Given** a restricted document and a caller outside its access, **When** they
   request it, **Then** the response is **404** — identical to an id that doesn't exist
   (the response must not reveal that a hidden document exists).
3. **Given** a restricted document and a caller inside its access, **When** they
   request it, **Then** 200 with the chunks.
4. **Given** an unknown id, **When** requested, **Then** **404**.
5. **Given** no identity headers, **When** a restricted document is requested,
   **Then** 404 (anonymous sees public content only).

### Edge Cases

- **Document id contains `/` and `:`** (`<source name>:<relative path>`), so the route
  must capture the full path (`{document_id:path}`); a percent-encoded id works too.
- **A document whose chunks are all hidden from the caller**: 404 (same as missing).
- **A document with zero chunks in the stores** (never synced): 404.
- **Ordering**: chunks by `position` then `id`.
- **URL-encoded ids**: `/v1/documents/docs%3Anotes.md` and `/v1/documents/docs:notes.md`
  reach the same document.
- **Existing routes unchanged**: `/v1/search`, `/v1/sources`, `/docs`, the OpenAPI
  schema gains this one path only.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `GET /v1/documents/{document_id:path}` MUST return 200 with the document
  id and its chunks (position order), the chunks the caller may see.
- **FR-002**: A document the caller cannot see MUST return **404**, indistinguishable
  from an unknown id (no existence leak; Principle I). The filter is applied in the
  store query, like every other read path (ADR 0002).
- **FR-003**: Stores MUST expose `document_chunks(document_id, principal)` returning
  the caller-visible chunks of that document, ordered; implemented for the in-memory
  stores and `PgVectorStore` (SQL `WHERE document_id = %s AND <ACL clause>`).
- **FR-004**: A caller's identity comes from the same dev headers as `/v1/search`
  (`X-OpenRAG-User`, `X-OpenRAG-Groups`; no headers = `anonymous`, public only).
- **FR-005**: Unknown id → 404. No new dependency; `/v1/search`, `/v1/sources`, the CLI
  and `/docs` are unchanged.
- **FR-006**: Tests MUST cover: public document returned with chunks in order;
  restricted document 404 for an outsider and anonymous; 200 for a member; unknown id
  404; an id with `/` and `:` resolves; existing routes and the OpenAPI schema unchanged
  (the new path present).

### Key Entities

- **Document id**: `<source name>:<relative path>` (existing).
- **Chunk**: existing model (`id`, `document_id`, `position`, `content`, `metadata`,
  `acl`); the response returns chunks without their embedding.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A visible document is fetched with all its chunks, in position order.
- **SC-002**: 0 hidden documents are returned to a caller who may not see them; the
  hidden case is a 404 identical to an unknown id.
- **SC-003**: Existing tests pass unchanged; the OpenAPI schema adds only this path.

## Assumptions

- The response shape is `{ "id": ..., "chunks": [Chunk...] }`; document-level metadata
  (title, url, source) is read from the chunks' metadata when present (chunk metadata
  already carries `path`/`breadcrumb`; title/url/source join with spec 003's chunker
  change in PR #31).
- Dev-mode identity headers are used as everywhere else (real auth is #4).
- No issue exists for this; it is the documented follow-through on the README's own API
  table and the feature breakdown's "not implemented" row.
