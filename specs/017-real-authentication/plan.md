# Implementation Plan: Real authentication

**Branch**: `017-real-authentication` | **Date**: 2027-01-01 | **Spec**: [spec.md](./spec.md) | **Issue**: [#4](https://github.com/iimranahmed/OpenRAG/issues/4)

## Summary

Replace trust in the `X-OpenRAG-User` / `X-OpenRAG-Groups` headers with verified
identities. A new required `auth` section chooses `dev` (today's headers, explicitly,
with a warning) or `secured`. In `secured` mode every endpoint but health needs
`Authorization: Bearer …`: either a JWT from the configured OIDC provider, verified by
OpenRAG against the provider's published keys (PyJWT, keys fetched and cached with the
existing async `httpx`), or an administrator-issued client secret. The caller's user name
is the provider-verified email (lower-cased), its groups come from the token's group
claim through an optional name mapping, and administrators (an admin group, or admin
clients) alone may sync and list sources. The permission query is unchanged: the verified
identity becomes the same `Principal` the stores already filter by. See
[research.md](./research.md).

## Technical Context

**Language/Version**: Python ≥ 3.11 (CI: 3.11, 3.12, 3.13)

**Primary Dependencies**: FastAPI, pydantic, httpx (existing); **new core dependency**
`PyJWT[crypto]` ≥ 2.8, < 3 (brings `cryptography`)

**Storage**: none new; no schema change. `Principal.user_id` may be `None`, which the
existing SQL treats as matching no user.

**Testing**: pytest; keys generated in tests, tokens signed with PyJWT, discovery and
JWKS served through `httpx.MockTransport` (no network); API suite in both modes;
pgvector suite for `None` user names and mapped groups; manual Keycloak check
(quickstart)

**Target Platform**: Linux server (Docker) and developer machines

**Project Type**: Python service (REST API + CLI), single package `src/openrag`

**Performance Goals**: identity verification p95 < 5 ms with cached keys (SC-005)

**Constraints**: never accept a token unverified (503 instead); no `none`/`HS*`
algorithms; secrets only from the environment; nothing secret in logs or responses;
startup never contacts the provider; minimal `api/app.py` churn (open PRs #36, #45, #51)

**Scale/Scope**: new `auth` package (~4 modules), `AuthConfig` in `core/config.py`,
`Principal` fields, dependency swap on 5 endpoints, health field, example config, README
"Authentication" section and upgrade note, ADR 0014; tests across unit, API and pgvector

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-checked after Phase 1 design.*

| Principle | Check | Status |
|---|---|---|
| I. Permission-Aware by Default | The permission filter is unchanged and now receives a verified identity. Unverified emails give no user name and missing groups give no groups, so every ambiguity narrows access. Tests prove exact visibility per identity (SC-003) on in-memory and pgvector stores. | ✅ |
| II. Source-Aware, Pluggable Components | Identity methods sit behind one `caller` dependency; OIDC and client credentials are configuration, not code paths per provider. | ✅ |
| III. Test-First, Against Real Dependencies | Tests first per story; stores exercised on real pgvector. The provider is external (like the model) and faked at its HTTP boundary with real keys and real signatures; a manual Keycloak check covers a real provider. Timing test run 3× before merge. | ✅ |
| IV. Check-Only Startup; Rebuild by Re-Sync | No schema change; startup validates config only and does not contact the provider. | ✅ |
| V. Simplicity and Honesty | One header for all callers, no sessions, no directory lookups; dev mode is explicit and reported in health; README states exactly what is and isn't verified. | ✅ |
| Technical constraints: security | Fulfils "dev-mode identity headers MUST NOT be used in production" (secured mode ignores them; dev mode is loud). Secrets from env only. | ✅ |
| Technical constraints: mypy strict, ruff | New code typed; PyJWT ships type hints. | ✅ |
| Workflow: ADR for project-wide decisions | ADR 0014: how callers are authenticated, identity → ACL terms, admin rule, dev mode. (0011–0013 are taken by #36, #32, #7.) | ✅ planned |

**Gate result: PASS** (no violations; Complexity Tracking not needed).

**Post-design re-check**: the contract ([contracts/auth-api.md](./contracts/auth-api.md))
covers FR-001..FR-003 and FR-011; the config contract and data model cover FR-004..FR-010
and FR-013; FR-012 and FR-014 follow from enforcing in the dependency before handlers and
leaving the stores' query unchanged. Breaking change (config needs `auth`) is documented
as an upgrade note (SC-007) and fails loudly per spec 004. **PASS.**

## Project Structure

### Documentation (this feature)

```text
specs/017-real-authentication/
├── plan.md              # this file
├── research.md          # R1–R13 decisions
├── data-model.md        # AuthConfig, OIDCConfig, ClientCredential, Principal changes, flow
├── quickstart.md        # automated + manual Keycloak validation
├── contracts/
│   ├── auth-api.md      # who may call what; 401/403/503 responses
│   └── auth-config.md   # `auth` examples and startup errors
└── tasks.md             # /speckit-tasks
```

### Source Code (repository root)

```text
src/openrag/
├── auth/
│   ├── __init__.py      # build_authenticator(config) -> Authenticator
│   ├── errors.py        # AuthError(reason) -> 401, ProviderUnavailable -> 503
│   ├── oidc.py          # discovery, KeySet cache/refresh, verify(token) -> claims
│   ├── clients.py       # ClientCredentials: constant-time secret matching
│   └── identity.py      # claims -> Principal (user claim, verified claim, groups, group_map, admin)
├── api/app.py           # `caller` / `admin_caller` dependencies replace `principal`; health field
├── core/config.py       # AuthConfig, OIDCConfig, ClientCredential; auth required
└── core/models.py       # Principal: user_id optional, admin, method

tests/
├── auth_helpers.py      # key generation, token signing, MockTransport provider
├── test_auth_config.py
├── test_auth_oidc.py
├── test_auth_clients.py
├── test_auth_identity.py
├── test_api_auth.py     # every endpoint × mode × credential case; secret scan
└── test_pgvector.py     # + None user name, mapped groups

docs/adr/0014-authenticate-api-callers.md
openrag.yaml.example, README.md (Authentication, upgrade note), pyproject.toml
```

**Structure Decision**: single package, new `openrag.auth` subpackage; the API module
only wires dependencies, keeping conflicts with open PRs small.

## Complexity Tracking

Not needed: no constitution violations.
