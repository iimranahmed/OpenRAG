# Research: Real authentication (spec 017)

All decisions below are also summarised in ADR 0014 (security model). There were no open
[NEEDS CLARIFICATION] items in the spec after the 2027-01-01 session.

## R1. Token verification library

- **Decision**: `PyJWT[crypto]` (>= 2.8, < 3) as a **core** dependency, used only for
  signature and claim verification (`jwt.decode` with an explicit key, algorithm allow-list,
  `issuer`, `audience`, `leeway`, required `exp`/`iss`/`aud`). Keys are fetched by OpenRAG
  itself (R2), not by PyJWT's `PyJWKClient`.
- **Rationale**: widely used, MIT-licensed, small, maintained; `cryptography` provides
  RSA/EC. A core dependency because authentication is required for every secured
  deployment (an optional extra would make the secure path the one that can be missing).
  `PyJWKClient` fetches keys with blocking `urllib` inside the request; OpenRAG's API is
  async, so keys are fetched with the existing `httpx` async client.
- **Alternatives**: `authlib`/`joserfc` (larger, OAuth client features not needed);
  `python-jose` (unmaintained, past CVEs); writing JOSE verification by hand (never).

## R2. Finding and caching the provider's keys

- **Decision**: from `auth.oidc.issuer`, read `{issuer}/.well-known/openid-configuration`,
  check its `issuer` equals the configured one exactly, and read `jwks_uri` (an explicit
  `auth.oidc.jwks_url` skips discovery). Keys are fetched lazily on the first request that
  needs them, cached in memory by `kid`, and refreshed when a token names an unknown `kid`,
  at most once per `auth.oidc.refresh_min_seconds` (default 60), and otherwise every
  `auth.oidc.cache_seconds` (default 3600). If keys can't be fetched, the request gets
  **503** with `Retry-After`; a token is never accepted unverified. Only HTTPS URLs are
  accepted, except `http://localhost`/`127.0.0.1` for local test providers.
- **Rationale**: FR-002, FR-013, the edge cases on key rotation and an unreachable
  provider; startup stays independent of the provider (same rule as models, spec 003).
- **Alternatives**: fetching at startup (startup would depend on the provider);
  refreshing on every unknown `kid` (forged tokens could flood the provider).

## R3. Accepted tokens

- **Decision**: `Authorization: Bearer <JWT>`. Accepted algorithms default to
  `RS256, PS256, ES256` (configurable within the asymmetric family); `none` and every
  `HS*` algorithm are refused whatever the configuration says, and the header `alg` must
  match the key's type. Required claims: `iss` (equal to the issuer), `aud` (contains
  `auth.oidc.audience`), `exp`; `nbf`/`iat` checked when present; `leeway_seconds`
  default 60, max 300.
- **Rationale**: FR-002; symmetric algorithms would make the verification key a shared
  secret, and algorithm confusion (RS→HS) is a classic JWT bypass.
- **Alternatives**: opaque tokens with the provider's introspection endpoint (a network
  call per request; breaks SC-005).

## R4. The caller's user name

- **Decision**: the user name comes from `auth.oidc.user_claim` (default `email`),
  lower-cased and stripped, and is used only if `auth.oidc.verified_claim` (default
  `email_verified`) is exactly `true`. `verified_claim` may be set to `null` only together
  with a `user_claim` other than `email` (e.g. Microsoft Entra ID's `upn`, or
  `preferred_username` in a single-tenant provider); the README explains why: an
  unverified `email` claim lets anyone who can set their own email in a multi-tenant
  provider impersonate someone (the "nOAuth" class of bugs). No user name → the caller
  matches no `acl_users` entry.
- **Rationale**: FR-004, US2 scenario 3; Jira ACLs hold lower-cased emails (spec 016).
- **Alternatives**: the `sub` claim (never matches a source ACL); trusting `email`
  unconditionally (impersonation).

## R5. Groups

- **Decision**: `auth.oidc.groups_claim` (default `groups`): a list of strings is used as
  is; a single string becomes a one-item list; anything else, a missing claim, or an
  overage marker (Entra's `_claim_names.groups` / `hasgroups`) gives **no groups** and
  logs a warning naming the user's `sub` (never the token). Then `auth.group_map` renames
  groups (a name may map to several); unmapped names pass through.
- **Rationale**: FR-005, FR-007 (clarification: token claim only, no directory lookup);
  access can only narrow.

## R6. Client credentials

- **Decision**: also `Authorization: Bearer <value>`. A value shaped like a JWT (three
  base64url segments) is verified as a token; anything else is compared with the
  configured client secrets. Each client: `name`, `secret_ref` (the environment variable
  holding the secret, as Jira's `auth.secret_ref`), `groups`, `admin` (default false).
  Secrets must be at least 32 characters (checked at startup, naming the client, never
  the value). Comparison: SHA-256 of the presented value against the SHA-256 of every
  configured secret with `hmac.compare_digest`, always over all clients (no early exit).
  The identity is `client:<name>` as user name, the configured groups, and the admin flag.
  Revocation = remove the client or change its secret, then restart.
- **Rationale**: FR-009, US3; one header for every caller keeps clients simple.
- **Alternatives**: OAuth client-credentials tokens from the provider (possible already:
  such tokens are plain OIDC tokens; this path is for deployments without one); a
  separate `X-API-Key` header (two ways to send a credential, more room for mistakes).

## R7. Authentication mode and configuration

- **Decision**: new `auth` section; `auth.mode` is `dev` or `secured`, and must be set:
  a configuration without `auth` (including no config file) makes `create_app` refuse to
  start with a message naming both options. `dev`: identity from the `X-OpenRAG-User` /
  `X-OpenRAG-Groups` headers exactly as today, every caller is an administrator (today's
  behaviour), a startup warning is logged, `/v1/health` reports `"auth": "dev"`; `oidc`,
  `clients`, `admin_group` or `group_map` alongside `dev` is refused. `secured`: at least
  one of `oidc` or `clients` is required; dev headers are ignored. `openrag.yaml.example`
  sets `mode: dev`.
- **Rationale**: FR-003, FR-010, SC-007, spec 004 ("fail loudly").
- **Alternatives**: defaulting to dev silently (the current risk, just renamed);
  defaulting to secured with nothing configured (refuses every request with no hint).

## R8. Administrators

- **Decision**: `auth.admin_group` (after group mapping) and clients with `admin: true`
  are administrators. `POST /v1/sources/{name}/sync` and `GET /v1/sources` require an
  administrator: 401 without identity, 403 otherwise. With neither configured, nobody is
  an administrator over the API (the CLI is unaffected).
- **Rationale**: FR-008, US4.

## R9. Where it is enforced

- **Decision**: a FastAPI dependency `caller` (every protected endpoint) and
  `admin_caller` (sync, sources) replace today's `principal` dependency; both run before
  the handler body (FR-012). `Principal` gains `admin: bool = False` and
  `method: Literal["dev", "oidc", "client"]`, and `user_id` becomes `str | None` (no
  verified user name). The stores and `ACL.allows` treat `None` as matching no user:
  in SQL `NULL = ANY(acl_users)` is NULL, i.e. false, which the pgvector suite asserts.
- **Rationale**: one place for the rule; the permission query itself does not change
  (FR-014, ADR 0002).

## R10. Responses and logging

- **Decision**: 401 with `WWW-Authenticate: Bearer realm="openrag", error="invalid_token",
  error_description="<reason>"` (RFC 6750) and `{"detail": "<reason>"}` where reason is one
  of: missing credentials, malformed token, invalid signature, expired, not yet valid,
  wrong issuer, wrong audience, unknown key, unknown client credential. 403
  `{"detail": "Administrator access required"}`. 503 with `Retry-After: 30` when keys
  can't be fetched. Logs carry the reason, `iss`, `kid` and `sub`, never the token or
  secret; a test scans captured logs and responses for them (SC-006).
- **Rationale**: FR-011, SC-006.

## R11. Tests without a real provider

- **Decision**: tests generate RSA and EC keys with `cryptography`, sign tokens with PyJWT,
  and serve discovery and JWKS through `httpx.MockTransport` (no network), covering every
  refusal reason, key rotation, refresh rate limiting and the 503 path. The API suite runs
  all endpoints in both modes. The pgvector suite checks a `None` user name and mapped
  groups against real Postgres. A manual check against Keycloak in Docker is in
  `quickstart.md`.
- **Rationale**: Constitution III; the provider is an external service like the model,
  faked at its HTTP boundary.

## R12. Performance (SC-005)

- **Decision**: with keys cached, verification is one signature check plus claim checks
  (well under 1 ms for RS256/ES256). A test times 1,000 verifications and asserts p95 < 5 ms,
  run three times in a row before merge (Constitution III, timing tests).

## R13. Overlap with open pull requests

- **Decision**: keep `api/app.py` changes to the dependency swap on five endpoints and the
  health field, so #36 (sync handler), #45 and #51 rebase cleanly. Tests that build
  `OpenRAGConfig` in code get `auth=AuthConfig(mode="dev")` through one shared helper.
