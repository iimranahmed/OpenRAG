---
description: "Task list for spec 017: real authentication"
---

# Tasks: Real authentication

**Input**: Design documents from `/specs/017-real-authentication/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/auth-api.md, contracts/auth-config.md, quickstart.md

**Tests**: MANDATORY (constitution, Principle III). Each story's tests are written first
and must fail before its implementation. Stories touching identity → ACL matching include
a test proving hidden content stays hidden (Principle I), on in-memory stores and on real
pgvector.

**Organization**: by user story. Stories: US1 proven identity (P1), US2 identity matches
source permissions (P1), US3 client credentials (P2), US4 administrators (P2), US5 dev
mode (P3).

## Format: `[ID] [P?] [Story] Description`

---

## Phase 1: Setup

- [X] T001 Add `PyJWT[crypto]>=2.8,<3` to `[project].dependencies` in pyproject.toml, install it in the dev venv, and confirm `mypy --strict` sees its type hints (research R1)
- [X] T002 [P] Create the package skeleton `src/openrag/auth/__init__.py`, `errors.py`, `oidc.py`, `clients.py`, `identity.py` with module docstrings only (plan › Source Code)
- [X] T003 [P] Create tests/auth_helpers.py: generate RSA and EC key pairs with `cryptography`, build a JWKS, sign tokens with PyJWT (any claims, `kid`, `alg`), and a `FakeProvider` serving `/.well-known/openid-configuration` and the JWKS through `httpx.MockTransport`, counting requests and able to rotate keys or go down (research R11)

---

## Phase 2: Foundational (blocks every story)

- [X] T004 Write failing tests in tests/test_auth_config.py for the `auth` section: every field rule of data-model.md `AuthConfig.mode`, `AuthConfig.oidc`, `AuthConfig.clients`, `AuthConfig.admin_group`, `AuthConfig.group_map`; `OIDCConfig.issuer`, `OIDCConfig.audience`, `OIDCConfig.jwks_url`, `OIDCConfig.user_claim`, `OIDCConfig.verified_claim`, `OIDCConfig.groups_claim`, `OIDCConfig.algorithms`, `OIDCConfig.leeway_seconds`, `OIDCConfig.cache_seconds`, `OIDCConfig.refresh_min_seconds`; `ClientCredential.name`, `ClientCredential.secret_ref`, `ClientCredential.groups`, `ClientCredential.admin`; and each startup error in contracts/auth-config.md (messages name the field, never a secret value)
- [X] T005 Implement `AuthConfig`, `OIDCConfig`, `ClientCredential` in src/openrag/core/config.py per data-model.md `AuthConfig.mode`, `AuthConfig.oidc`, `AuthConfig.clients`, `AuthConfig.admin_group`, `AuthConfig.group_map`, `OIDCConfig.issuer`, `OIDCConfig.audience`, `OIDCConfig.jwks_url`, `OIDCConfig.user_claim`, `OIDCConfig.verified_claim`, `OIDCConfig.groups_claim`, `OIDCConfig.algorithms`, `OIDCConfig.leeway_seconds`, `OIDCConfig.cache_seconds`, `OIDCConfig.refresh_min_seconds`, `ClientCredential.name`, `ClientCredential.secret_ref`, `ClientCredential.groups`, `ClientCredential.admin` and add `auth: AuthConfig | None = None` to `OpenRAGConfig`; client secrets are resolved from the environment and `.env` the same way `load_config` resolves variables, at app build time, not stored in the model's repr
- [X] T006 Write failing tests in tests/test_models.py and tests/test_pgvector.py for data-model.md `Principal.user_id` = `None`: `ACL.allows` is false unless public or a group matches, and on real pgvector vector, keyword and hybrid search return only public and group-matching rows for a `None` user (Principle I)
- [X] T007 Change `Principal` in src/openrag/core/models.py per data-model.md `Principal.user_id` (optional), `Principal.admin`, `Principal.method`; make every store and `ACL.allows` handle `None` (src/openrag/indexing/*.py), keeping mypy strict clean
- [X] T008 Add a shared test helper (tests/conftest.py fixture or `tests/config_helpers.py`) that builds configs with `auth=AuthConfig(mode="dev")`, and switch every in-code `OpenRAGConfig(...)` and YAML fixture in tests/ to it, so the existing suite keeps using dev headers unchanged
- [X] T009 Write failing tests in tests/test_api.py: `create_app` with a config lacking `auth` (and `load_config` with no file) refuses to start with the message in contracts/auth-config.md naming both options; and in tests/test_cli.py, `openrag sync` and `openrag search` still run with a config lacking `auth` (the CLI is out of scope for this feature and must keep working, FR-008 note)
- [X] T010 In src/openrag/api/app.py, refuse to build the app when `config.auth is None` (research R7), build the authenticator once via `openrag.auth.build_authenticator(config)`, and replace the `principal` dependency with a `caller` dependency that, in dev mode, returns today's header identity with `admin=True, method="dev"` (research R9); add `auth: AuthConfig(mode: dev)` to openrag.yaml.example
- [X] T011 Run the whole existing suite (unit + pgvector): it must pass unchanged apart from T008's config helper

**Checkpoint**: config, `Principal` and the `caller` dependency exist; dev mode behaves as today.

---

## Phase 3: User Story 1 - Only a proven identity can search and ask (P1) 🎯 MVP

**Goal**: in `secured` mode, only valid provider tokens reach search, query and documents.

**Independent Test**: FakeProvider + content restricted per user/group; valid, expired,
forged, wrong-issuer, wrong-audience, unknown-key and missing tokens, and dev headers.

### Tests (write first)

- [X] T012 [P] [US1] tests/test_auth_oidc.py: verification accepts a valid RS256 and ES256 token; refuses each reason in contracts/auth-api.md (missing, malformed, invalid signature, expired, not yet valid, wrong issuer, wrong audience, unknown key) with the exact `detail`; refuses `alg: none`, `HS256` signed with the public key (algorithm confusion), and an `alg` not in `OIDCConfig.algorithms` (data-model.md); honours `OIDCConfig.leeway_seconds`
- [X] T013 [P] [US1] tests/test_auth_oidc.py: discovery checks the document's `issuer` equals `OIDCConfig.issuer`; `OIDCConfig.jwks_url` skips discovery; keys are fetched lazily (none at construction); an unknown `kid` triggers at most one refresh per `OIDCConfig.refresh_min_seconds` (a burst of 100 forged tokens sent concurrently with `asyncio.gather` → 1 fetch); keys expire after `OIDCConfig.cache_seconds`; rotated keys are picked up without a restart; provider down → `ProviderUnavailable`, never acceptance
- [X] T014 [P] [US1] tests/test_api_auth.py: secured mode with OIDC — `/v1/search`, `/v1/query` (fake LLM) and `/v1/documents/{id}` return 401 with the `WWW-Authenticate` header for each refusal reason, 503 with `Retry-After: 30` when the provider is down, 200 with a valid token; dev headers alone → 401 and, alongside a valid token, don't change the identity; `/v1/health` is 200 without a token; an unauthenticated request to an unknown document or source is 401, not 404 (FR-012)
- [X] T015 [P] [US1] tests/test_api_auth.py: permission test — with content restricted to `payments` and to `alice@acme.test`, a valid token for a `payments` member sees the group content only, a non-member sees neither, and restricted text never reaches the fake LLM's prompt (Principle I)

### Implementation

- [X] T016 [US1] src/openrag/auth/errors.py: `AuthError(reason)` with the reasons of contracts/auth-api.md, `ProviderUnavailable`; mapping to 401 (with `WWW-Authenticate`) and 503 (with `Retry-After`)
- [X] T017 [US1] src/openrag/auth/oidc.py: discovery, `KeySet` cache and rate-limited refresh guarded by an `asyncio.Lock` so concurrent unknown-`kid` requests share one fetch (FR-013), with the app's async `httpx` client, HTTPS rule for `OIDCConfig.issuer`/`OIDCConfig.jwks_url`, and `verify(token) -> claims` with PyJWT (explicit key, algorithm allow-list, issuer, audience, leeway, required claims) per research R2–R3
- [X] T018 [US1] src/openrag/auth/__init__.py: `Authenticator` for secured mode that reads `Authorization: Bearer`, verifies JWT-shaped values with oidc.py, and returns a `Principal(method="oidc")` built by identity.py (user and groups filled in US2; until then user from `email` only if verified, no groups)
- [X] T019 [US1] src/openrag/api/app.py: secured-mode `caller` uses the authenticator on `/v1/search`, `/v1/query`, `/v1/documents/{id}`; exception handlers for `AuthError`/`ProviderUnavailable`; the httpx client is closed in the lifespan
- [X] T020 [US1] Logging: each refusal logs reason, `iss`, `kid`, `sub` at INFO/WARNING; never the token (src/openrag/auth/oidc.py, __init__.py)

**Checkpoint**: MVP — secured search with provider tokens.

---

## Phase 4: User Story 2 - The proven identity matches source permissions (P1)

**Goal**: user names and groups from tokens match source ACL terms.

**Independent Test**: Jira-style content restricted to an email, files content restricted
to a configured group; tokens whose groups need mapping, don't, or are missing.

### Tests (write first)

- [X] T021 [P] [US2] tests/test_auth_identity.py: claims → `Principal` — `OIDCConfig.user_claim` lower-cased and stripped, used only when `OIDCConfig.verified_claim` is exactly `true` (missing, `false`, `"true"` → no user); `verified_claim: null` with `user_claim: upn`; `OIDCConfig.groups_claim` list / single string / other type / missing / Entra overage marker (`_claim_names.groups`, `hasgroups`) → groups or none, overage logged with `sub`; `AuthConfig.group_map` one-to-one, one-to-many, unmapped pass-through (data-model.md)
- [X] T022 [P] [US2] tests/test_api_auth.py: US2 acceptance scenarios 1–4 end to end (in-memory stores): `Alice@Acme.test` matches `alice@acme.test`; `Payments Team` mapped to `payments`; unverified email sees only group and public content; no email and no groups → public only
- [X] T023 [P] [US2] tests/test_pgvector.py: the same identities against real pgvector (vector, keyword and hybrid search): each sees exactly the expected documents, 0 extra, 0 missing (SC-003)

### Implementation

- [X] T024 [US2] src/openrag/auth/identity.py: `principal_from_claims(claims, oidc, group_map)` per research R4–R5 and data-model.md `Principal.user_id`, `Principal.groups`
- [X] T025 [US2] Wire identity.py into the authenticator (src/openrag/auth/__init__.py), replacing T018's interim mapping

**Checkpoint**: US1 + US2 = usable secured deployment for people.

---

## Phase 5: User Story 3 - Applications call OpenRAG with their own credentials (P2)

**Goal**: service clients authenticate with configured secrets.

**Independent Test**: one client with group `support`; right, wrong and removed secrets.

### Tests (write first)

- [X] T026 [P] [US3] tests/test_auth_clients.py: a matching secret yields `Principal(user_id="client:<name>", groups=ClientCredential.groups, admin=ClientCredential.admin, method="client")` (data-model.md); a wrong secret → `Unknown client credential`; matching checks every client (no early exit: assert the compare function is called once per client); `ClientCredential.secret_ref` variable missing or under 32 characters → startup error naming client and variable, not the value
- [X] T027 [P] [US3] tests/test_api_auth.py: client-only secured config — a client with `support` sees what a `support` member sees and nothing else; a removed client (new app from a config without it) → 401; OIDC + clients together route JWT-shaped values to OIDC and others to clients
- [X] T028 [P] [US3] tests/test_api_auth.py: secret scan — run every auth test path with log capture and assert no token, client secret, or SHA-256 of a secret appears in any log record or response body/header (SC-006)

### Implementation

- [X] T029 [US3] src/openrag/auth/clients.py: load secrets via `ClientCredential.secret_ref` at build time, keep only SHA-256 digests, constant-time match over all clients per research R6
- [X] T030 [US3] src/openrag/auth/__init__.py: route non-JWT bearer values to clients.py; `secured` mode with only `clients` works without any OIDC settings

---

## Phase 6: User Story 4 - Only administrators manage sources (P2)

**Goal**: sync and source listing limited to administrators.

**Independent Test**: admin token, admin client, ordinary token, no token.

### Tests (write first)

- [X] T031 [P] [US4] tests/test_api_auth.py: `POST /v1/sources/{name}/sync` and `GET /v1/sources` — member of `AuthConfig.admin_group` (after `AuthConfig.group_map`) → allowed; client with `ClientCredential.admin: true` → allowed; ordinary token or client → 403 `Administrator access required`; no token → 401; dev headers (`X-OpenRAG-User` plus `X-OpenRAG-Groups` naming the admin group) without a token → 401, never admin (SC-002); with neither admin group nor admin client configured → 403 for everyone (data-model.md)

### Implementation

- [X] T032 [US4] src/openrag/auth/identity.py: set `Principal.admin` from `AuthConfig.admin_group` after mapping (data-model.md)
- [X] T033 [US4] src/openrag/api/app.py: `admin_caller` dependency (403 unless `admin`) on the sync and sources endpoints

---

## Phase 7: User Story 5 - Local development stays simple and can't leak into production (P3)

**Goal**: explicit, visible dev mode.

**Independent Test**: dev mode, secured mode, neither.

### Tests (write first)

- [X] T034 [P] [US5] tests/test_api_auth.py: dev mode logs a startup warning that identities are not verified; `/v1/health` returns `"auth": "dev"` in dev and `"secured"` in secured mode; dev headers set the identity exactly as before; `mode: dev` with any of `AuthConfig.oidc`, `AuthConfig.clients`, `AuthConfig.admin_group`, `AuthConfig.group_map` refuses to start (data-model.md)

### Implementation

- [X] T035 [US5] src/openrag/api/app.py: dev-mode startup warning and the `auth` field in `/v1/health` (contracts/auth-api.md)

---

## Phase 8: Polish & cross-cutting

- [X] T036 [P] tests/test_auth_oidc.py: timing test — 1,000 verifications with cached keys, p95 < 5 ms (SC-005); run it three times in a row before merge
- [X] T037 [P] docs/adr/0014-authenticate-api-callers.md: decision, identity → ACL terms, admin rule, dev mode, rejected alternatives (research R1–R10); link it from docs/adr/README.md
- [X] T038 [P] README.md: "Authentication" section (dev vs secured, OIDC setup for Keycloak, Okta, Entra ID with `upn`, Google; group claim setup and overage; admin group; client credentials; why unverified emails are ignored), update the "Try it" examples and API tables (401/403/503, admin-only endpoints), and an upgrade note (add `auth: {mode: dev}`), so a new administrator can connect a provider in under 15 minutes (SC-004, SC-007)
- [X] T039 [P] Update the `api/app.py` module docstring, docs/feature-breakdown.md (F2.1 status), and the constitution-referenced dev-header note where it says "replaced in Phase 2"
- [X] T040 Gates: `ruff check`, `ruff format --check`, `mypy src`, unit tests, the pgvector suite three runs in a row with 0 leftover tables
- [X] T041 Manual validation per quickstart.md with Keycloak in Docker (every row of the manual table, and the upgrade check); record results in the PR description

---

## Dependencies & execution order

- Phase 1 → Phase 2 → stories. T004→T005; T006→T007; T008 after T005; T009→T010→T011.
- US1 (Phase 3) first (MVP). US2 depends on US1's authenticator (T018). US3 depends on
  Phase 2 only and may run alongside US2 (different modules; T030 touches
  `auth/__init__.py` after T025). US4 depends on US2 (group mapping) and US3 (admin
  clients). US5 depends on Phase 2 only.
- Polish after all stories; T040 and T041 last.

## Parallel examples

- Phase 1: T002, T003 together.
- US1 tests: T012, T013, T014, T015 together (different files or independent test groups).
- US2 tests: T021, T022, T023 together.
- US3 tests: T026, T027, T028 together; US5 (T034–T035) can proceed alongside US3.
- Polish: T036–T039 together.

## Implementation strategy

1. MVP = Phases 1–3: provider tokens protect search, query and documents.
2. Add US2 (identity mapping): the first deployable increment for people.
3. Add US3 and US4 (service clients, admin-only source management).
4. US5 and polish; gates; manual Keycloak check; one PR closing #4.
