# OpenRAG

**A next-generation Retrieval-Augmented Generation platform that unifies your organization's knowledge — code, tickets, documents, wikis and databases — into one permission-aware, continuously synced, queryable brain.**

> **Status:** 🚧 Early design / pre-alpha. This README describes the target architecture and scope. APIs and components are subject to change.

---

## Table of Contents

- [Why OpenRAG?](#why-openrag)
- [Key Features](#key-features)
- [Supported Sources](#supported-sources)
- [Architecture](#architecture)
- [How It Works](#how-it-works)
  - [Ingestion Pipeline](#1-ingestion-pipeline)
  - [Source-Aware Chunking](#2-source-aware-chunking)
  - [Indexing](#3-indexing)
  - [Retrieval](#4-retrieval)
  - [Generation](#5-generation)
- [Security & Permissions](#security--permissions)
- [Getting Started](#getting-started)
- [Configuration](#configuration)
- [Authentication](#authentication)
- [API Overview](#api-overview)
- [Evaluation & Observability](#evaluation--observability)
- [Project Structure](#project-structure)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

---

## Why OpenRAG?

Most RAG systems are built for a single document type: they chunk PDFs into fixed-size pieces, embed them, and run a vector search. Real enterprise knowledge doesn't look like that:

- **Code** has structure — functions, classes, call graphs, and commit history.
- **Jira tickets** have relationships — epics, links, assignees, status transitions and comments.
- **Confluence pages** have hierarchy, macros, tables and attachments.
- **Databases** hold structured facts best answered with a query, not a similarity search.
- **Permissions** differ for every source, and an answer must never leak content a user can't see.

OpenRAG treats each source on its own terms, then joins them in a single retrieval layer so a question like:

> *"Why was the retry logic in the payments service changed last quarter, and which customers were affected?"*

can be answered by combining a **git commit**, the **Jira ticket** it references, the **Confluence post-mortem**, and a **SQL query** against the incidents database — with citations to each.

---

## Key Features

| Capability | Description |
|---|---|
| 🔌 **Pluggable connectors** | First-class connectors for code, Jira, Confluence, PDFs, office docs, databases and more, with an SDK for writing your own. |
| 🔄 **Incremental sync** | Webhooks + change-data-capture keep the index fresh; only changed content is re-processed. |
| 🧩 **Source-aware chunking** | AST-based chunking for code, section-based for docs, thread-based for tickets, schema-aware for databases. |
| 🔍 **Hybrid retrieval** | Dense vectors + sparse/BM25 + metadata filters, fused and reranked. |
| 🕸️ **Knowledge graph** | Entities and relationships (services, people, tickets, tables) extracted across sources for multi-hop reasoning. |
| 🗃️ **Text-to-SQL / structured QA** | Questions about structured data are answered by generating and safely executing read-only queries. |
| 🤖 **Agentic RAG** | A planner decomposes complex questions, routes sub-queries to the right retrievers/tools, and self-checks answers. |
| 🔐 **Permission-aware** | Source ACLs are mirrored and enforced at query time — users only retrieve what they can already access. |
| 📎 **Grounded citations** | Every answer links back to the exact file/line, ticket, page section or query that supports it. |
| 🧠 **Model-agnostic** | Plug in any LLM or embedding provider — hosted APIs or self-hosted models. |
| 📊 **Built-in evaluation** | Retrieval and answer-quality metrics, golden datasets and regression tracking. |
| 🏢 **Multi-tenant** | Workspaces, quotas and isolated indexes for teams or customers. |

---

## Supported Sources

| Category | Sources | Notes |
|---|---|---|
| **Codebases** | GitHub, GitLab, Bitbucket, local Git repos | AST parsing (Tree-sitter), symbol graph, commits, PRs & review comments |
| **Issue tracking** | Jira, Linear, GitHub Issues | Issues, comments, links, epics, sprints, custom fields |
| **Wikis** | Confluence, Notion, SharePoint, GitBook | Page hierarchy, tables, attachments, page-level permissions |
| **Documents** | PDF, DOCX, PPTX, XLSX, Markdown, HTML, TXT | Layout-aware parsing, OCR for scanned docs, table & image extraction |
| **Databases** | PostgreSQL, MySQL, SQL Server, Oracle, Snowflake, BigQuery, MongoDB | Schema introspection, text-to-SQL, optional row-level sampling for semantic search |
| **Cloud storage** | Google Drive, OneDrive, S3, Azure Blob, GCS | File-type detection and routing to the right parser |
| **Communication** | Slack, Microsoft Teams, Email | Threads, channels, attachments *(planned)* |
| **APIs & Web** | REST/OpenAPI, websites, sitemaps | Crawling with rate limiting and robots.txt support |
| **Custom** | Connector SDK | Implement a small interface to add any source |

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        A1[Git Repos]
        A2[Jira]
        A3[Confluence]
        A4[PDF / Docs]
        A5[Databases]
        A6[Cloud Storage]
    end

    subgraph Ingestion["Ingestion Layer"]
        C[Connectors] --> Q[(Event Queue)]
        Q --> P[Parsers & Extractors]
        P --> CH[Source-Aware Chunkers]
        CH --> EN[Enrichment<br/>metadata · entities · summaries]
        EN --> EM[Embedding Workers]
    end

    subgraph Storage["Knowledge Layer"]
        V[(Vector Index)]
        K[(Keyword Index)]
        G[(Knowledge Graph)]
        M[(Metadata & ACL Store)]
        O[(Object Store<br/>raw docs)]
    end

    subgraph Query["Query Layer"]
        API[API Gateway] --> AU[AuthN / AuthZ]
        AU --> PL[Query Planner / Agent]
        PL --> HR[Hybrid Retriever]
        PL --> SQL[Text-to-SQL Engine]
        PL --> GR[Graph Retriever]
        HR --> RR[Reranker]
        GR --> RR
        SQL --> SY
        RR --> SY[Answer Synthesizer<br/>+ Citations]
    end

    Sources --> C
    EM --> V & K
    EN --> G & M
    P --> O
    HR --> V & K & M
    GR --> G
    SQL --> A5
    SY --> LLM[[LLM Provider]]
    SY --> UI[Web UI · Chat · Slack Bot · IDE · REST/SDK]
```

### Core components

| Component | Responsibility | Default implementation (swappable) |
|---|---|---|
| **API Gateway** | REST / streaming API, auth, rate limits | FastAPI |
| **Connector workers** | Pull/push data from sources, track cursors | Python workers |
| **Event queue** | Decouple ingestion stages, retries, backpressure | Redis Streams / Kafka |
| **Vector index** | Dense similarity search | pgvector / Qdrant / Weaviate / Milvus |
| **Keyword index** | BM25 / sparse search | OpenSearch / Elasticsearch / Tantivy |
| **Knowledge graph** | Entities & relationships | Neo4j / PostgreSQL (Apache AGE) |
| **Metadata & ACL store** | Documents, chunks, sync state, permissions | PostgreSQL |
| **Object store** | Raw and parsed artifacts | S3 / MinIO / local disk |
| **LLM gateway** | Unified access to chat, embedding & rerank models | Provider adapters |
| **Web UI** | Chat, source management, admin, evaluation | React / Next.js |

---

## How It Works

### 1. Ingestion Pipeline

1. **Connect** – A connector authenticates (OAuth, API token, service account) and enumerates content.
2. **Sync** – Full sync on first run; afterwards incremental sync via webhooks, CDC, or cursor-based polling.
3. **Parse** – Content is normalized into a common `Document` model with structure (sections, tables, code symbols) preserved.
4. **Chunk** – A source-specific chunker splits content along natural boundaries.
5. **Enrich** – Metadata, entities, keywords, and optional LLM-generated summaries/questions are attached to each chunk.
6. **Embed & index** – Chunks are embedded and written to the vector, keyword and graph stores along with their ACLs.
7. **Tombstone** – Deleted or permission-revoked content is removed from every index.

All stages are idempotent and content-hashed, so re-runs only process what changed.

### 2. Source-Aware Chunking

| Source | Strategy |
|---|---|
| Code | Tree-sitter AST → function/class-level chunks, with file path, imports, signatures and docstrings as context. Symbol references feed the knowledge graph. |
| Jira / Issues | One parent chunk per issue (summary, description, fields) + comment-thread chunks; links become graph edges. |
| Confluence / Wikis | Heading-based sections that keep their breadcrumb (`Space › Page › Section`); tables kept intact. |
| PDF / Office | Layout-aware parsing (headers, columns, tables, figures); OCR fallback; semantic splitting with overlap. |
| Databases | Schema docs (tables, columns, types, FKs, comments) for text-to-SQL; optional sampled rows for semantic lookup. |

Each chunk keeps a **parent pointer**, enabling *small-to-big* retrieval: match on a precise chunk, then expand to its surrounding context.

### 3. Indexing

Every chunk is stored with:

```json
{
  "chunk_id": "chk_8f2a...",
  "document_id": "doc_jira_PAY-1423",
  "source": "jira",
  "content": "...",
  "embedding": [/* dense vector */],
  "sparse": {/* BM25 / SPLADE terms */},
  "metadata": {
    "project": "PAY",
    "type": "bug",
    "status": "Done",
    "updated_at": "2026-09-14T10:22:00Z",
    "url": "https://jira.example.com/browse/PAY-1423"
  },
  "acl": { "groups": ["eng-payments"], "users": [], "public": false },
  "parent_id": "doc_jira_PAY-1423#root",
  "entities": ["payments-service", "RetryPolicy"]
}
```

### 4. Retrieval

1. **Query understanding** – intent classification, query rewriting, HyDE / multi-query expansion, filter extraction (e.g. *"last quarter"* → date range).
2. **Routing** – the planner chooses retrievers: semantic search, keyword search, graph traversal, text-to-SQL, or a combination.
3. **Hybrid search** – dense + sparse results merged with Reciprocal Rank Fusion, pre-filtered by the user's ACLs.
4. **Reranking** – cross-encoder reranker selects the most relevant passages.
5. **Context assembly** – deduplication, parent expansion and token-budgeted packing.

### 5. Generation

- Answers are synthesized **only** from retrieved context, with inline citations (`[1]`, `[2]`, …) linking to the source.
- A **groundedness check** flags or regenerates claims not supported by the context.
- Streaming responses, follow-up conversations and configurable answer styles (concise, detailed, code-focused).

---

## Security & Permissions

Security is a core design goal, not an add-on.

- **ACL mirroring** – Source permissions (Jira project roles, Confluence space/page restrictions, repo access, Drive sharing) are synced and stored with each chunk.
- **Query-time enforcement** – Retrieval is pre-filtered by the requesting user's identity and groups; content they cannot see is never sent to the LLM.
- **Authenticated callers** – API callers prove who they are with an OpenID Connect token or a client secret; verified emails and mapped groups are matched against source permissions (see [Authentication](#authentication)).
- **Read-only database access** – Text-to-SQL runs with read-only credentials, statement allow-lists, row limits and timeouts.
- **Secrets management** – Connector credentials are encrypted at rest and can be loaded from Vault / cloud secret managers.
- **PII handling** – Optional PII detection and redaction during ingestion.
- **Audit logging** – Every query, retrieved chunk and answer is logged for compliance.
- **Data residency** – Fully self-hostable, including with local embedding and LLM models.

---

## Getting Started

### Prerequisites

- Docker & Docker Compose
- Python 3.11+
- Node.js 20+ (for the web UI)
- API key for an LLM/embedding provider, **or** a locally hosted model

### Quick start (local development)

```bash
# 1. Clone the repository
git clone https://github.com/<your-org>/OpenRAG.git
cd OpenRAG

# 2. Install into a virtualenv (creates .venv)
make install

# 3. Configure
cp .env.example .env
cp openrag.yaml.example openrag.yaml   # edit sources and providers

# 4. Run the checks (test-integration starts a throwaway pgvector container)
make test lint typecheck
make test-integration

# 5. Start the API (http://localhost:8000/docs)
make api
```

### Try it

**In the browser:** start the stack with `make up` (Postgres and the API in Docker), then
open the interactive API page at **http://localhost:8000/docs**.

1. Expand **POST /v1/sources/{name}/sync**, click **Try it out**, enter `local-docs`
   (a source name from `openrag.yaml`) and click **Execute**.
2. Expand **POST /v1/search**, click **Try it out**, set the request body to
   `{"query": "retry policy"}` and click **Execute**. Results show each chunk's text,
   its `breadcrumb` (file › heading) and score.
3. The **x-openrag-user** / **x-openrag-groups** fields set who is searching (the
   example config uses `auth.mode: dev`, where these headers are trusted; see
   [Authentication](#authentication)). `local-docs` is public in the example config, so
   everyone sees it; give a source `access: {groups: [eng]}` (see
   [Access control for sources](#access-control-for-sources)) and only callers with
   `eng` in **x-openrag-groups** will find it.

Running the API outside Docker with `make api`? It needs Postgres too, because the
example `openrag.yaml` uses pgvector: start just the database with
`docker compose -f deploy/docker-compose.yml up -d --wait postgres` first, or set both
`vector_store` and `keyword_store` to `type: memory` (nothing is kept between restarts).

This is the API's developer page, not an end-user search UI; that is planned in
[#12](https://github.com/iimranahmed/OpenRAG/issues/12).

**From the command line:**

```bash
# Index a local folder in memory and run a hybrid search over it (no database needed)
.venv/bin/openrag search "retry policy" --path ./docs

# Through the API: sync a source from openrag.yaml, then search it
curl -X POST localhost:8000/v1/sources/local-docs/sync
curl localhost:8000/v1/sources    # last_sync: when each source was last synced, and counts
curl -X POST localhost:8000/v1/search -H 'Content-Type: application/json' \
     -H 'X-OpenRAG-User: alice' -H 'X-OpenRAG-Groups: eng' \
     -d '{"query": "retry policy"}'
```

### Run with Docker

```bash
make up      # creates .env / openrag.yaml from the examples if missing, builds, starts
make logs    # follow API logs
make down    # stop (data is kept in the `openrag_pgdata` volume)
```

This starts **Postgres + pgvector** and the **API** on `http://localhost:8000`
(interactive docs at `/docs`). Ports are bound to localhost only.

- `openrag.yaml` is mounted read-only into the API container. Edit it and
  `docker compose -f deploy/docker-compose.yml restart api` to apply.
- `./docs` is mounted at `/app/docs`. Mount more folders in `deploy/docker-compose.yml`
  to index other content.
- To use a real embedding model, set `OPENAI_API_KEY` in `.env` and switch
  `embeddings` in `openrag.yaml` to `provider: openai`. Changing dimensions needs a new
  `vector_store.table`.
- If the API refuses to start because the chunk table doesn't match the configuration
  (e.g. it was created before full-text search, or with another embedding model, size or
  stemming language), drop it and sync again. Tables created before OpenRAG recorded the
  embedding model start with a warning instead; rebuild them the same way to enable the
  model check. OpenRAG keeps that record as a comment on the table's `embedding` column:
  don't change it. Syncing is safe to repeat:
  `docker compose -f deploy/docker-compose.yml exec postgres psql -U openrag -c 'DROP TABLE openrag_chunks'`
  Dropping the table also makes OpenRAG forget where each source's last sync stopped, so
  the next sync of every source is a full one.
- Tables built before the ACL GIN indexes were dropped ([#26](https://github.com/iimranahmed/OpenRAG/issues/26))
  still carry `acl_users` / `acl_groups` indexes that no query uses. They are harmless
  and left in place; to reclaim the space, drop them by hand
  (`DROP INDEX openrag_chunks_acl_users_idx, openrag_chunks_acl_groups_idx;`) or rebuild
  the table as above. New tables don't create them.
- Backends that aren't wired in yet (OpenSearch, Redis, MinIO) are behind
  `--profile full`; Neo4j is behind `--profile graph`.

### What works today

| Area | Status |
|---|---|
| Domain model (`Document`, `Chunk`, `ACL`), config loader with `${ENV}` expansion | ✅ |
| Connectors: local files, local Git repo (tracked files) with incremental sync | ✅ |
| Connectors: Jira, Confluence, databases | 🚧 stubs (return HTTP 501) |
| Heading-aware text chunking with breadcrumbs | ✅ |
| **pgvector store**: HNSW cosine index, ACL filter in SQL, idempotent upserts | ✅ |
| **Postgres full-text search** on the same table (stemming, heading boost, ACL in SQL) | ✅ |
| Hybrid search: keyword + vector fused with Reciprocal Rank Fusion | ✅ |
| Embeddings: any OpenAI-compatible API, or an offline hashing embedder for dev | ✅ |
| In-memory keyword (BM25) and vector stores for dev/tests | ✅ |
| API: `/v1/health`, `/v1/sources`, `/v1/sources/{name}/sync`, `/v1/search` | ✅ |
| **Answer generation** (`/v1/query`): cited answers from Claude or any OpenAI-compatible model, permission-aware | ✅ |
| Sync state kept with the index: restarts continue where the last sync stopped | ✅ |
| **Authentication**: OIDC tokens, client credentials, admin-only source management (`auth.mode: secured`) | ✅ |
| OpenSearch keyword store, reranking, streaming answers, web login ([#12](https://github.com/iimranahmed/OpenRAG/issues/12)) | 🚧 planned |

> The example config uses `auth.mode: dev`: the caller's identity comes from the
> `X-OpenRAG-User` / `X-OpenRAG-Groups` headers, unverified. **Do not expose it to other
> people;** use `auth.mode: secured` ([Authentication](#authentication)).

---

## Configuration

OpenRAG is configured via environment variables and a `openrag.yaml` file.

```yaml
auth:
  mode: dev                      # required; see Authentication

llm:
  provider: anthropic            # anthropic | openai | azure | bedrock | ollama | vllm
  model: claude-sonnet-5-5
  temperature: 0.1

embeddings:
  provider: openai               # any OpenAI-compatible API; "hash" for offline dev
  model: text-embedding-3-large
  dimensions: 3072
  batch_size: 128

reranker:
  provider: local
  model: bge-reranker-v2-m3

vector_store:
  type: pgvector                 # pgvector | memory (qdrant, weaviate, milvus planned)
  url: ${VECTOR_STORE_URL}
  table: openrag_chunks

keyword_store:
  type: postgres                 # postgres | memory (opensearch planned)
  text_search_config: english

graph_store:
  enabled: true
  type: neo4j
  url: ${NEO4J_URL}

retrieval:
  top_k: 50
  rerank_top_k: 8
  fusion: rrf
  query_expansion: [rewrite, hyde]

sources:
  - type: jira
    name: payments-jira
    url: https://your-domain.atlassian.net
    auth: { type: api_token, secret_ref: JIRA_TOKEN }
    projects: [PAY, CORE]
    sync: { mode: incremental, schedule: "*/15 * * * *" }

  - type: github
    name: platform-repos
    org: your-org
    repos: ["payments-*", "core-api"]
    include: ["**/*.py", "**/*.ts", "**/*.md"]
    auth: { type: github_app, secret_ref: GITHUB_APP_KEY }

  - type: postgres
    name: analytics-db
    dsn_ref: ANALYTICS_DB_RO_DSN
    mode: text_to_sql
    schemas: [public, reporting]
```

### Access control for sources

Sources whose system has no permissions of its own (`files`, `git`) **must** say who may
see them; OpenRAG refuses to start otherwise, naming each source that is missing it:

```yaml
sources:
  - type: files
    name: local-docs
    options: { path: ./docs }
    access: { public: true }            # everyone

  - type: git
    name: payments-service
    options: { path: ~/code/payments-service }
    access: { groups: [payments], users: [alice] }   # only these
```

- `public` must be `true` or `false`; `users` and `groups` are lists of names, matched
  exactly against the caller's identity (see [Authentication](#authentication)).
- Access that grants no one is an error.
- Removing a source from `openrag.yaml` does not yet remove what was already indexed
  from it: those chunks stay searchable under their old access until deleted
  ([#6](https://github.com/iimranahmed/OpenRAG/issues/6)).
- Sources with their own permissions (Jira, Confluence, databases) take access from
  the source system; `access` is rejected for them.
- After changing a source's `access`, restart and sync it: the whole source is
  re-indexed once so unchanged files get the new rules too.

Details: [the `access` contract](specs/001-connector-acl/contracts/source-access-config.md)
and [ADR 0008](docs/adr/0008-per-source-access-settings.md).

#### Upgrading from a version without `access`

1. Add `access:` to every `files` and `git` source in your `openrag.yaml` (use
   `{public: true}` to keep today's behaviour for a source). Without it the new version
   will not start.
2. Sync every source right after upgrading
   (`curl -X POST localhost:8000/v1/sources/<name>/sync`). Content indexed by the old
   version keeps its old, public access until its source is synced again.
3. The `cursor` shown by `GET /v1/sources` now ends in `|access=<fingerprint>`; treat it
   as opaque.

### Configuration mistakes are reported, not ignored

- **Source names must be unique.** Two sources with the same `name` stop OpenRAG from
  starting, naming the duplicates.
- **A config file you point to must exist.** If `OPENRAG_CONFIG` (or `--config`) names a
  file that isn't there, OpenRAG refuses to start and shows the path. Without it, a
  missing `./openrag.yaml` simply means built-in defaults.
- **Syncing a source whose folder or repository is missing** (or isn't a folder, can't be
  read, or isn't a Git repository) fails with **409** and a message such as
  `Source 'docs': /app/docs does not exist`; nothing already indexed changes. An existing
  but empty folder syncs fine with 0 documents.

Details: [the error contract](specs/004-fail-loud-config/contracts/errors.md).

### Skipped files

Files and git sources index text files. A file is **skipped** instead of failing the
sync when:

- its content is **binary** (contains a NUL byte: images, archives, compiled files, and
  also UTF-16 text and PDF/Office files until parsers exist,
  [#9](https://github.com/iimranahmed/OpenRAG/issues/9)), judged by content, not name;
- it is **unreadable** (no permission, a folder that can't be entered, deleted mid-sync).
  It is checked again on every later sync until it can be read, even if nothing about the
  file changed (fixing permissions doesn't change a file's date). A locked folder is
  reported only if the source could include files from it: one that `include` can't
  reach, or (for git) one with no tracked files, is left out.

Every skip is reported. The sync result has `skipped_count` and a `skipped` list
(first 50, each with `path` and `reason`), and the API log has one line per file:

```json
{"source": "my-repo", "documents": 41, "chunks": 212, "cursor": "…",
 "skipped_count": 1, "skipped": [{"path": "docs/diagram.png", "reason": "binary"}]}
```

The list shows file paths, including from restricted sources, so treat sync as an
operator action (it will be limited to operators once real authentication lands,
[#4](https://github.com/iimranahmed/OpenRAG/issues/4)). Details:
[the sync result contract](specs/002-skip-binary-files/contracts/sync-result.md) and
[ADR 0009](docs/adr/0009-connectors-skip-and-report.md).

---

## Authentication

Every API call except `GET /v1/health` runs as a caller, and search results, answers and
documents are filtered by that caller's identity. `auth.mode` in `openrag.yaml` says how
the caller is identified. It is required: without it the API refuses to start.

| Mode | Who the caller is | Use for |
|---|---|---|
| `dev` | Whatever the `X-OpenRAG-User` / `X-OpenRAG-Groups` headers say. **Not verified**; everyone is an administrator. A warning is logged at startup and `/v1/health` shows `"auth": "dev"`. | Your own machine only |
| `secured` | Proven by `Authorization: Bearer <token-or-client-secret>`; the `X-OpenRAG-*` headers are ignored | Anything other people can reach |

```yaml
auth:
  mode: dev        # local development
```

### Secured mode with an OpenID Connect provider

Callers send an access or ID token from your identity provider. OpenRAG checks its
signature with the provider's public keys (fetched from the provider when first needed
and cached), the issuer, the audience and the expiry. It never calls the provider per
request and never needs the provider to start.

```yaml
auth:
  mode: secured
  oidc:
    issuer: https://login.example.com/realms/acme   # exactly the token's "iss"
    audience: openrag                                # must be in the token's "aud"
  admin_group: openrag-admins      # may sync and list sources
  group_map:                       # provider group name → name used in source access
    "Payments Team": payments
```

| Provider | `issuer` | Notes |
|---|---|---|
| Keycloak | `https://<host>/realms/<realm>` | Add an audience mapper for `openrag` and a "Group Membership" mapper named `groups` with "Full group path" off. Users' emails must be marked verified. |
| Okta | `https://<org>.okta.com/oauth2/<server-id>` | Add a `groups` claim, and the email with `email_verified`, to the authorization server's access tokens, or send ID tokens (`audience` = client ID), which carry both. |
| Microsoft Entra ID | `https://login.microsoftonline.com/<tenant-id>/v2.0` | Set `user_claim: upn` and `verified_claim: null` (Entra's `email` is not verified). Groups arrive as object IDs: map them with `group_map`. |
| Google | `https://accounts.google.com` | ID tokens; `audience` is your OAuth client ID. Google sends no groups. |

**The user name** is the token's `email` claim, lower-cased, used only when
`email_verified` is exactly `true`: in some providers people can set their own email, and
an unverified one would let them pose as someone else. A caller without a verified user
name still sees public content and their groups' content. To use another claim set
`user_claim` (and `verified_claim`, or `null` for a claim the provider guarantees, such
as Entra's `upn`).

**Groups** come only from the token's `groups` claim (`groups_claim` to rename it), then
`group_map` renames them; unmapped names are used as they are. If a user is in too many
groups the provider may leave them out of the token ("overage"): that caller then gets
no groups and a warning is logged. Ask the provider to send only the groups OpenRAG uses.

If the provider's keys can't be fetched, requests get 503 with `Retry-After: 30`; a token
is never accepted unchecked. Other settings, with defaults: `jwks_url` (skip discovery),
`algorithms` (`[RS256, PS256, ES256]`; `none` and `HS*` are never accepted),
`leeway_seconds` (60), `cache_seconds` (3600), `refresh_min_seconds` (60).

### Secured mode with client credentials

For applications (a support bot, a scheduled job) without a provider token:

```yaml
auth:
  mode: secured
  clients:
    - name: support-bot
      secret_ref: OPENRAG_CLIENT_SUPPORT_BOT   # the variable holding the secret
      groups: [support]
    - name: nightly-sync
      secret_ref: OPENRAG_CLIENT_NIGHTLY_SYNC
      admin: true
```

Put the secrets in the environment or `.env` (at least 32 characters, e.g.
`openssl rand -base64 48`), and send one as `Authorization: Bearer <secret>`. The client
is identified as `client:<name>` with the listed groups. To revoke a client, remove it or
change its secret and restart. `oidc` and `clients` can be used together.

### Administrators

`POST /v1/sources/{name}/sync` and `GET /v1/sources` need an administrator: a member of
`admin_group` (after `group_map`) or a client with `admin: true`. Others get 403; with
neither configured, nobody can use them over the API (the CLI still works).

### Responses

| Status | Meaning |
|---|---|
| 401 | No credentials, or they were refused. `detail` says why (e.g. `Token expired`, `Wrong token audience`, `Unknown client credential`); the `WWW-Authenticate` header says the same. |
| 403 | `Administrator access required` |
| 503 | The identity provider's keys can't be fetched right now; retry after 30 s. |

Tokens and secrets are never logged or returned. Details: [ADR 0014](docs/adr/0014-authenticate-api-callers.md), [spec 017](specs/017-real-authentication/spec.md).

### Upgrading from a version without `auth`

The API no longer starts without an `auth` section; it tells you so. Add this to your
`openrag.yaml` (in Docker, the one next to the Makefile) to keep the previous behaviour:

```yaml
auth:
  mode: dev
```

Then switch to `mode: secured` before anyone else can reach the server.

---

## API Overview

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/v1/query` | Ask a question; returns answer + citations (streaming planned, [#30](https://github.com/iimranahmed/OpenRAG/issues/30)) |
| `POST` | `/v1/search` | Retrieval only; returns ranked chunks |
| `GET` | `/v1/sources` | List configured sources and sync status |
| `POST` | `/v1/sources` | Register a new source |
| `POST` | `/v1/sources/{id}/sync` | Trigger a sync (`423` if that source is already syncing) |
| `DELETE` | `/v1/sources/{id}` | Remove a source and its indexed data |
| `GET` | `/v1/documents/{id}` | Fetch a document and its chunks (the caller's visible chunks; 404 if unknown or hidden) |
| `POST` | `/v1/feedback` | Submit answer feedback (👍 / 👎, corrections) |
| `GET` | `/v1/health` | Health check (no credentials needed; reports the `auth` mode) |

Every endpoint except `/v1/health` needs a caller ([Authentication](#authentication));
listing and syncing sources need an administrator.

### Asking questions (`/v1/query`)

OpenRAG retrieves the passages **you** may see, sends only those to the language model,
and returns an answer whose `[n]` markers each point to a cited document. If the sources
don't cover the question, it says so instead of guessing.

**Setup:** the default model is Claude (`llm.provider: anthropic`). Give it credentials:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

In Docker, put `ANTHROPIC_API_KEY=...` in `.env` (the image includes the Anthropic SDK;
for local installs use `pip install -e ".[anthropic]"`). To keep data on your own
machines, point `llm` at a local OpenAI-compatible model (Ollama, vLLM): see
`openrag.yaml.example`. Without credentials `/v1/query` returns 503; search and sync keep
working.

**Example request**

```bash
curl -X POST http://localhost:8000/v1/query \
  -H "Content-Type: application/json" \
  -H "X-OpenRAG-User: alice" -H "X-OpenRAG-Groups: eng" \
  -d '{"question": "Why did we change the payment retry policy?", "sources": ["local-docs"]}'
```

**Example response**

```json
{
  "answer": "Gateway timeouts are now retried with exponential backoff [1].",
  "citations": [
    {"id": 1, "document_id": "local-docs:payments.md", "title": "payments.md",
     "source": "files", "url": "file:///app/docs/payments.md"}
  ],
  "latency_ms": 1840
}
```

| Status | When |
|---|---|
| 200 | An answer, or "I couldn't find an answer to that in the sources available to you." with no citations |
| 400 | `"stream": true` (not supported yet, [#30](https://github.com/iimranahmed/OpenRAG/issues/30)), or an unknown name in `sources` |
| 422 | Empty or over-long question (max 2,000 characters), or the model declined to answer |
| 502 / 503 / 504 | The model provider failed or cut the answer off / isn't configured or is busy / timed out (never a partial answer) |

Citation titles and links come from metadata written at sync time: after upgrading, sync
your sources again to get links. Details: [the `/v1/query` contract](specs/003-answer-generation/contracts/query-api.md)
and [ADR 0010](docs/adr/0010-answer-generation.md).

SDKs for **Python** and **TypeScript** are planned.

---

## Evaluation & Observability

- **Retrieval metrics** – Recall@k, MRR, nDCG against golden question sets.
- **Answer metrics** – faithfulness/groundedness, answer relevance, citation accuracy (LLM-as-judge + human review).
- **Regression suite** – run evals in CI whenever chunking, embedding or prompt settings change.
- **Tracing** – OpenTelemetry traces for every stage (rewrite → retrieve → rerank → generate).
- **Dashboards** – sync health, index size, latency, token cost and user feedback.

---

## Project Structure

```text
OpenRAG/
├── src/openrag/
│   ├── core/                # Document model, interfaces (Protocols), config
│   ├── connectors/          # files, git, jira, confluence, database + registry
│   ├── parsers/             # PDF, Office, HTML, code (Tree-sitter)
│   ├── chunking/            # Source-aware chunkers
│   ├── embeddings/          # Embedding model adapters
│   ├── indexing/            # pgvector, keyword & graph stores
│   ├── retrieval/           # Hybrid search, fusion, reranking, graph, text-to-SQL
│   ├── generation/          # Prompting, synthesis, citations, groundedness
│   ├── security/            # AuthN/Z, ACL sync, PII redaction
│   ├── eval/                # Evaluation harness
│   ├── worker/              # Ingestion pipeline & sync jobs
│   ├── api/                 # FastAPI service
│   └── cli.py               # `openrag` command
├── web/                     # Web UI (Next.js, planned)
├── tests/
├── deploy/
│   ├── docker-compose.yml
│   └── Dockerfile
├── docs/
│   ├── adr/                  # Architecture Decision Records
│   └── connectors/
├── specs/                   # Spec Kit feature specs (spec.md, plan.md, tasks.md)
├── .specify/                # Spec Kit templates, scripts and constitution
├── .claude/skills/          # Spec Kit skills for Claude Code
├── .github/workflows/ci.yml
├── openrag.yaml.example
├── .env.example
├── Makefile
└── pyproject.toml
```

---

## Roadmap

The phases below are broken down into features, current status, issues and dependencies in
[`docs/feature-breakdown.md`](docs/feature-breakdown.md); live status is on the
[project board](https://github.com/users/iimranahmed/projects/1).

### Phase 1 — Foundation (MVP)
- [ ] Core document model & connector SDK
- [ ] Connectors: local files (PDF, DOCX, Markdown), Git repositories
- [ ] Hybrid retrieval (pgvector + BM25) with reranking
- [ ] Answer generation with citations
- [ ] REST API, CLI, Docker Compose deployment

### Phase 2 — Enterprise Sources
- [ ] Jira & Confluence connectors with ACL sync
- [ ] GitHub / GitLab (PRs, issues, review comments)
- [ ] Incremental sync via webhooks
- [ ] SSO (OIDC/SAML) & permission-aware retrieval
- [ ] Web UI: chat, source management

### Phase 3 — Intelligence
- [ ] Knowledge graph extraction & graph retrieval
- [ ] Text-to-SQL for relational databases & warehouses
- [ ] Agentic query planner with multi-hop reasoning
- [ ] Evaluation harness & dashboards

### Phase 4 — Scale & Ecosystem
- [ ] Multi-tenancy & quotas
- [ ] Kubernetes Helm chart & horizontal scaling
- [ ] Slack / Teams bot, IDE extension, MCP server
- [ ] Python & TypeScript SDKs
- [ ] Connector marketplace

---

## Development Workflow (spec-driven)

OpenRAG is built with [Spec Kit](https://github.com/github/spec-kit) and tracked on the
[OpenRAG project board](https://github.com/users/iimranahmed/projects/1). Project rules
live in [`.specify/memory/constitution.md`](.specify/memory/constitution.md).

| Board column | Step | In Claude Code |
|---|---|---|
| **Backlog** | An issue describes the need | — |
| **Spec** | From an up-to-date `main`: create the feature branch, then write `specs/NNN-feature/spec.md` (what & why, acceptance criteria) on it | `/speckit-specify` (creates the branch first), `/speckit-clarify` |
| **Planned** | Technical plan and task list (tests mandatory), checked against the constitution | `/speckit-plan`, `/speckit-tasks`, `/speckit-analyze` |
| **In progress** | Implement on the same branch, test-first | `/speckit-implement` |
| **In review** | Pull request with `Closes #N`; CI and code review clean | — |
| **Done** | Merged (moved automatically) | — |

Setup for contributors: install [uv](https://docs.astral.sh/uv/), then
`uv tool install specify-cli --from git+https://github.com/github/spec-kit.git@v1.5.1`.
The Spec Kit skills, including the git extension that creates the feature branch, are
already in `.claude/skills/` and `.specify/extensions/`.

**Resuming or switching features.** Spec Kit remembers the active feature in
`.specify/feature.json`, which is local (gitignored) and does *not* follow `git switch`.
After cloning, or when moving between feature branches, point it at the right spec
before running `/speckit-plan`, `/speckit-tasks` or `/speckit-implement`:

```bash
git switch 003-git-connector-acl
echo '{"feature_directory": "specs/003-git-connector-acl"}' > .specify/feature.json
```

Otherwise the commands fail with `Feature directory not found` (fresh clone) or quietly
use the previous feature's directory (after switching).

Don't `export SPECIFY_FEATURE_DIRECTORY`: it overrides `feature.json` for as long as the
shell lives (and rewrites it to match), so later commands, including a new
`/speckit-specify`, would keep using the old feature. If it is set, run
`unset SPECIFY_FEATURE_DIRECTORY` before switching or starting a feature.

---

## Contributing

Contributions are welcome! To get started:

1. Fork the repository and create a feature branch: `git checkout -b feature/my-connector`
2. Follow the coding standards and add tests for your changes.
3. Run the checks: `make test lint typecheck`
4. Open a pull request describing the change and its motivation.

New connectors are a great first contribution — see [`docs/connectors/writing-a-connector.md`](docs/connectors/writing-a-connector.md).

The reasons behind the main design choices (pgvector, permissions in the query, rank
fusion, full-text search, check-only startup) are recorded in
[`docs/adr/`](docs/adr/README.md). Read them before changing those areas, and add an ADR
for any new project-wide decision.

---

## License

License to be decided (e.g. Apache 2.0 or MIT). Add a `LICENSE` file before the first public release.
