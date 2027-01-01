# Feature Breakdown

How OpenRAG's roadmap breaks down into features and capabilities, what exists today,
and what each feature depends on. Last reviewed **2026-12-28** against `main` (136a318).

This is the map; the [project board](https://github.com/users/iimranahmed/projects/1)
is the live status. Each feature maps to one or more board issues, where they exist
(features marked _none yet_ have none). When a feature starts,
`/speckit-specify` turns its entry into `specs/NNN-feature/spec.md`, and `/speckit-tasks`
breaks it into tasks; this document stays at the capability level. Project-wide design
choices are in [`docs/adr/`](adr/README.md).

**Status:** ✅ done · 🟡 partial · 🧱 stub (interface or placeholder only) · ⬜ not started
**Priority / size** are the board's fields (P0 highest; XS–XL).

---

## Summary

| Phase | Feature | Status | Issue | Priority | Size |
|---|---|---|---|---|---|
| 1 | [F1.1 Core model and connector SDK](#f11-core-model-and-connector-sdk) | ✅ | — | — | — |
| 1 | [F1.2 Local files and Git connectors](#f12-local-files-and-git-connectors) | 🟡 | ~~[#17](https://github.com/iimranahmed/OpenRAG/issues/17)~~ ✅, ~~[#20](https://github.com/iimranahmed/OpenRAG/issues/20)~~ ✅, [#9](https://github.com/iimranahmed/OpenRAG/issues/9) | P1 | M |
| 1 | [F1.3 Ingestion pipeline and sync](#f13-ingestion-pipeline-and-sync) | 🟡 | ~~[#5](https://github.com/iimranahmed/OpenRAG/issues/5)~~ ✅, [#6](https://github.com/iimranahmed/OpenRAG/issues/6) | P1 | S, M |
| 1 | [F1.4 Hybrid retrieval](#f14-hybrid-retrieval) | 🟡 | [#10](https://github.com/iimranahmed/OpenRAG/issues/10), [#15](https://github.com/iimranahmed/OpenRAG/issues/15), ~~[#22](https://github.com/iimranahmed/OpenRAG/issues/22)~~ ✅ | P2 | M, M |
| 1 | [F1.5 Answer generation with citations](#f15-answer-generation-with-citations) | ✅ | ~~[#3](https://github.com/iimranahmed/OpenRAG/issues/3)~~ ✅, [#30](https://github.com/iimranahmed/OpenRAG/issues/30) | P2 | M |
| 1 | [F1.6 API, CLI and deployment](#f16-api-cli-and-deployment) | 🟡 | ~~[#13](https://github.com/iimranahmed/OpenRAG/issues/13)~~ ✅, ~~[#21](https://github.com/iimranahmed/OpenRAG/issues/21)~~ ✅ | — | — |
| 2 | [F2.1 Authentication and identity](#f21-authentication-and-identity) | 🟡 | ~~[#4](https://github.com/iimranahmed/OpenRAG/issues/4)~~ ✅ | P0 | L |
| 2 | [F2.2 Jira connector](#f22-jira-connector) | 🧱 | [#7](https://github.com/iimranahmed/OpenRAG/issues/7) | P1 | L |
| 2 | [F2.3 Confluence connector](#f23-confluence-connector) | 🧱 | [#8](https://github.com/iimranahmed/OpenRAG/issues/8) | P1 | L |
| 2 | [F2.4 GitHub / GitLab connector](#f24-github--gitlab-connector) | ⬜ | _none yet_ | — | — |
| 2 | [F2.5 Incremental sync via webhooks](#f25-incremental-sync-via-webhooks) | ⬜ | _none yet_ | — | — |
| 2 | [F2.6 Web UI](#f26-web-ui) | ⬜ | [#12](https://github.com/iimranahmed/OpenRAG/issues/12) | P2 | L |
| 3 | [F3.1 Text-to-SQL](#f31-text-to-sql) | 🧱 | [#11](https://github.com/iimranahmed/OpenRAG/issues/11) | P2 | XL |
| 3 | [F3.2 Evaluation harness](#f32-evaluation-harness) | 🧱 | _none yet_ | — | — |
| 3 | [F3.3 Knowledge graph](#f33-knowledge-graph) | ⬜ | _none yet_ | — | — |
| 3 | [F3.4 Agentic query planner](#f34-agentic-query-planner) | ⬜ | _none yet_ | — | — |
| 4 | [F4.1 Multi-tenancy and quotas](#f41-multi-tenancy-and-quotas) | ⬜ | _none yet_ | — | — |
| 4 | [F4.2 Kubernetes and horizontal scaling](#f42-kubernetes-and-horizontal-scaling) | ⬜ | _none yet_ | — | — |
| 4 | [F4.3 Integrations: Slack, Teams, IDE, MCP](#f43-integrations-slack-teams-ide-mcp) | ⬜ | _none yet_ | — | — |
| 4 | [F4.4 SDKs](#f44-sdks) | ⬜ | _none yet_ | — | — |
| 4 | [F4.5 Connector marketplace](#f45-connector-marketplace) | ⬜ | _none yet_ | — | — |

## Dependencies

```mermaid
flowchart LR
  F17["#17 Connector ACLs"] --> F22["F2.2 Jira"]
  F17 --> F23["F2.3 Confluence"]
  F21 --> F22
  F21 --> F23
  F17 --> F24["F2.4 GitHub/GitLab"]
  F21["F2.1 Auth (#4)"] --> F26["F2.6 Web UI (#12)"]
  F21 --> F41["F4.1 Multi-tenancy"]
  F21 --> F43["F4.3 Integrations"]
  F5["#5 Sync state"] --> F25["F2.5 Webhooks"]
  F6["#6 Deletions"] --> F25
  F15A["F1.5 Answers (#3)"] --> F26
  F15A --> F34["F3.4 Agentic planner"]
  F15A --> F43
  F32["F3.2 Evaluation"] --> F10["#10 Reranking (tuning)"]
  F32 --> F34
  F31["F3.1 Text-to-SQL (#11)"] --> F34
  F33["F3.3 Knowledge graph"] --> F34
```

Two things gate most of the roadmap: **connector ACLs (#17)**, because every
permission-aware source builds on them, and **real authentication (#4)**, because
nothing should be exposed beyond a developer machine without it.

## Suggested order

1. ~~**#17 Connector ACLs**~~ (done, ADR 0008) and ~~**#20 binary files in Git**~~
   (done, ADR 0009).
2. ~~**#3 Answer generation**~~ (done, ADR 0010).
3. ~~**#5 Sync state**~~ (done, ADR 0011) + **#6 deletions** (P1): makes indexes
   trustworthy over time.
4. **#4 Authentication** (P0, L): required before any shared deployment.
5. **#9 PDF/Office**, then **#7 Jira** and **#8 Confluence** (P1): first enterprise sources.
6. **F3.2 Evaluation**: before tuning retrieval (#10, #15), so changes are measured.
7. **#12 Web UI**, then Phase 3 and 4 features as priorities dictate.

---

## Phase 1: Foundation (MVP)

### F1.1 Core model and connector SDK
✅ Done. `Document`, `Chunk`, `ACL`, `Principal`, `ScoredChunk`, `Citation`, `Answer`
(`core/models.py`); protocols for `Connector`, `Chunker`, `Embedder`, `Searcher`,
`ChunkStore`, `Reranker`, `LLM` (`core/interfaces.py`); connector registry;
`openrag.yaml` config with `${VAR}` expansion. Guide:
[writing a connector](connectors/writing-a-connector.md).

### F1.2 Local files and Git connectors
🟡 Partial.

| Capability | Status | Issue |
|---|---|---|
| Local files: Markdown, text, reStructuredText (`include` globs) | ✅ | |
| Git working tree: tracked files; binary and unreadable files skipped and reported | ✅ | #20, ADR 0009 |
| Missing or invalid source folder / repository fails the sync clearly (409) | ✅ | #28 (spec 004) |
| Configurable ACL per source, not public by default | ✅ | #17, ADR 0008 |
| PDF, DOCX, other Office formats (`parsers/` is a stub) | ⬜ | #9 |
| Code-aware parsing: symbols via Tree-sitter | ⬜ | _none yet_ |
| Git history: commits, blame | ⬜ | → F2.4 |

### F1.3 Ingestion pipeline and sync
🟡 Partial.

| Capability | Status | Issue |
|---|---|---|
| Connector → chunker → embedder → store pipeline (`worker/pipeline.py`) | ✅ | |
| Heading-aware chunking with breadcrumbs (`TextChunker`) | ✅ | |
| Idempotent upserts; incremental sync with a cursor | ✅ | |
| Embedders: offline hashing (dev), OpenAI-compatible API | ✅ | |
| Sync state persisted with the index across restarts | ✅ | #5 (spec 006) |
| Remove chunks of documents deleted at the source | ⬜ | #6 |
| Background / scheduled sync workers | ⬜ | _none yet_ |

### F1.4 Hybrid retrieval
🟡 Partial.

| Capability | Status | Issue |
|---|---|---|
| Vector search: pgvector HNSW, cosine | ✅ | ADR 0001 |
| Keyword search: Postgres full-text | ✅ | #2, ADR 0004 |
| Rank fusion (RRF) across searchers | ✅ | ADR 0003 |
| Permission filtering in the query | ✅ | ADR 0002 |
| In-memory stores for tests and local runs | ✅ | |
| Reranking (cross-encoder or API) | 🧱 protocol only | #10 |
| Keyword search performance on large tables | ⬜ | #15 |
| Detect an embedding model change, not just a size change | ✅ | #22 (spec 005) |

### F1.5 Answer generation with citations
✅ Done (#3, ADR 0010): `POST /v1/query` answers from the passages the caller may see,
with checked `[n]` citations, "no answer found" when the sources don't cover it, and
Claude or any OpenAI-compatible model. Open: streaming (#30), groundedness scoring (F3.2).

Breakdown: provider-agnostic LLM client (OpenAI-compatible first) · prompt that uses
only retrieved, permission-filtered chunks · citations linking each claim to chunks and
source URLs · "not found in sources" when retrieval is empty · streaming responses ·
groundedness check (later, with F3.2).

### F1.6 API, CLI and deployment
🟡 Partial.

| Capability | Status | Issue |
|---|---|---|
| API: `GET /v1/health`, `GET /v1/sources`, `POST /v1/sources/{name}/sync`, `POST /v1/search`; interactive page at `/docs` | ✅ | |
| API: `POST /v1/query` | ✅ | #3 (streaming: #30) |
| API: `POST /v1/sources` (register a source), `DELETE /v1/sources/{id}` (remove a source and its data) | ⬜ listed in the README, not implemented | _none yet_ |
| API: `GET /v1/documents/{id}` (document and its chunks) | ✅ | spec 013 |
| API: `POST /v1/feedback` (answer feedback) | ⬜ listed in the README, not implemented | _none yet_ (with F1.5 / F3.2) |
| CLI: `version`, `serve`, `sources`, `search` | ✅ | |
| Docker Compose: Postgres + API; optional services behind profiles | ✅ | |
| CI on Python 3.11–3.13 with real pgvector | ✅ | #13 |
| Error when an explicitly set config file is missing | ✅ | #21 (spec 004) |
| Duplicate source names rejected at startup | ✅ | #25 (spec 004) |

## Phase 2: Enterprise sources

### F2.1 Authentication and identity
🟡 API authentication done (#4, spec 017, ADR 0014): `auth.mode` dev or secured;
OpenID Connect tokens verified locally · client credentials for applications · verified
email and token groups (renamed by `group_map`) matched against source ACLs ·
administrators for sync and source listing · dev headers only in dev mode. Still to do:
browser login for the web UI (#12) · SAML · group lookup from a directory (when tokens
can't carry every group) · per-source user-ID mapping for sources that don't use emails.

### F2.2 Jira connector
🧱 Stub (`connectors/jira.py` raises `NotImplementedError`). Issue #7 (P1, L). Depends
on #17 and #4 (mapping identity-provider users to Jira users). Breakdown: API auth (token / OAuth) · issues, comments and attachments as
documents (chunked by thread) · project and issue-security permissions mapped to `ACL`
· incremental sync by `updated` · deletions (#6).

### F2.3 Confluence connector
🧱 Stub (`connectors/confluence.py`). Issue #8 (P1, L). Depends on #17 and #4
(mapping identity-provider users to Confluence users). Breakdown:
API auth · pages and attachments, chunked by section with page-tree breadcrumbs · space
and page restrictions mapped to `ACL` · incremental sync · deletions (#6).

### F2.4 GitHub / GitLab connector
⬜ No issue yet. Depends on #17. Breakdown: pull requests, issues and review comments ·
commit history and blame · repository visibility and team access mapped to `ACL`.

### F2.5 Incremental sync via webhooks
⬜ No issue yet. Depends on #5 and #6. Breakdown: webhook endpoints per source with
signature checks · a job queue so sync runs outside the request · retries and
back-pressure · periodic full reconciliation as a safety net.

### F2.6 Web UI
⬜ Issue #12 (P2, L). Depends on #4 for anything beyond local use, and on #3 for chat.
Breakdown: search page (first; possibly served by the API) · chat with citations ·
source management and sync status · identity display.

## Phase 3: Intelligence

### F3.1 Text-to-SQL
🧱 Stub (`connectors/database.py`). Issue #11 (P2, XL). Breakdown: schema indexing
(tables, columns, descriptions) · SQL generation from questions · read-only role,
row limits and timeouts (constitution) · per-user database permissions · results
returned with the SQL used.

### F3.2 Evaluation harness
🧱 Stub (`eval/` is empty). No issue yet. Breakdown: question / expected-source
datasets · retrieval metrics (recall@k, MRR) · answer metrics (groundedness, citation
accuracy) · CI regression runs · dashboards. Should come before retrieval tuning.

### F3.3 Knowledge graph
⬜ No issue yet (Neo4j is an optional Compose profile). Breakdown: entity and relation
extraction during ingestion · graph store · graph-aware retrieval as another
`Searcher` · permissions on graph nodes.

### F3.4 Agentic query planner
⬜ No issue yet. Depends on F1.5, F3.1, F3.2, F3.3. Breakdown: query decomposition ·
choosing retrievers per sub-question (search, SQL, graph) · multi-hop reasoning with
cited intermediate steps · cost and step limits.

## Phase 4: Scale and ecosystem

### F4.1 Multi-tenancy and quotas
⬜ No issue yet. Depends on F2.1. Tenant isolation in stores and config · per-tenant
quotas and rate limits · usage metering.

### F4.2 Kubernetes and horizontal scaling
⬜ No issue yet. Helm chart · separate API and worker deployments · scaling guidance
for Postgres and embeddings.

### F4.3 Integrations: Slack, Teams, IDE, MCP
⬜ No issue yet. Depends on F1.5 and F2.1. Slack and Teams bots · IDE extension · MCP
server exposing search and answers to AI assistants, with per-user permissions.

### F4.4 SDKs
⬜ No issue yet. Python and TypeScript clients generated from the OpenAPI spec.

### F4.5 Connector marketplace
⬜ No issue yet. Packaging and discovery for third-party connectors built on F1.1.

---

## Keeping this up to date

- When a feature's status changes, update its row here in the same pull request.
- A new feature gets an entry here and a board issue; `/speckit-specify` starts from it.
- When an item says _none yet_ and work is about to start, open its issue first.
