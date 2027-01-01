# 0014. Authenticate API callers: OIDC tokens and client credentials, explicit dev mode

- **Status:** Accepted
- **Date:** 2027-01-01
- **Related:** [#4](https://github.com/iimranahmed/OpenRAG/issues/4), [spec 017](../../specs/017-real-authentication/spec.md), [ADR 0002](0002-enforce-permissions-in-the-store-query.md), [#12](https://github.com/iimranahmed/OpenRAG/issues/12)

## Context

Permissions are enforced inside the store query (ADR 0002), but until now the identity
they were checked against came from the `X-OpenRAG-User` / `X-OpenRAG-Groups` headers,
which any caller can set. Every permission guarantee was only as strong as those
headers, and anyone could sync sources. The project needs callers to *prove* who they
are, an identity that matches the names sources put in their ACLs, a way for
applications to call the API, and a local-development mode that can't end up in
production by accident.

## Decision

- **`auth.mode` is required**: `dev` or `secured`. A configuration without `auth` makes
  the API refuse to start, with a message naming both options. The CLI is unaffected.
- **`secured`: `Authorization: Bearer <value>`**, one header for every caller. A value
  shaped like a JWT is verified as an OpenID Connect token; anything else is compared
  with configured client secrets. The `X-OpenRAG-*` headers are ignored.
- **Tokens are verified locally** with PyJWT: the provider's public keys (discovery,
  issuer checked, or an explicit `jwks_url`), one algorithm from an asymmetric
  allow-list (`none` and `HS*` never), issuer, audience, expiry with bounded leeway.
  Keys are fetched lazily, cached by `kid`, refreshed on an unknown `kid` at most once
  per `refresh_min_seconds` behind one lock (forged tokens can't flood the provider).
  No keys → 503 with `Retry-After`; a token is never accepted unverified. Startup never
  contacts the provider.
- **Identity → ACL terms.** The user name is `user_claim` (default `email`) lower-cased,
  used only when `verified_claim` (default `email_verified`) is exactly `true`; Entra ID
  uses `upn` with no verified claim. Groups come only from the token's groups claim
  (no directory lookup), renamed by `group_map`; an overage or odd claim gives no
  groups. Doubt always means *less* access.
- **Client credentials**: per client a name, the variable holding its secret (at least
  32 characters), groups and an admin flag. Only SHA-256 digests are kept; a presented
  value is compared with every client in constant time. Identity `client:<name>`.
- **Administrators** (sync, source listing): members of `admin_group` after mapping and
  clients with `admin: true`. Nobody else, and nobody at all if neither is configured:
  403. Authentication runs before the endpoint's own checks, so 401 comes before 404.
- **Dev mode** keeps the header identity, makes everyone an administrator, logs a
  warning at startup and reports `"auth": "dev"` in `/v1/health`; combining it with any
  secured-mode setting is refused.
- **`Principal.user_id` may be `None`** (no verified user name): it matches no user ACL
  entry, in memory and in SQL (`NULL = ANY(acl_users)` is not true). The permission query
  itself is unchanged (ADR 0002).
- Tokens, secrets and their hashes never appear in logs or responses; refusals log the
  reason, `iss`, `kid` and `sub`.

## Consequences

- Permission guarantees now rest on the provider's signature, not on a header.
- Upgrading needs one line (`auth: {mode: dev}`) to keep today's behaviour; the error
  says so. Shared deployments need a provider or client secrets.
- Group names depend on what the provider puts in tokens; large directories must limit
  the groups claim (overage gives no groups, which is safe but surprising; logged).
- Revoking a client means removing it or changing its secret and restarting; a user's
  token stays valid until it expires (typically minutes).
- Browser login for the web UI is a separate concern (#12); this decision covers API
  callers that already have a token.

## Alternatives considered

- **Token introspection per request**: a network call on every request; too slow.
- **PyJWT's `PyJWKClient`**: fetches keys with blocking calls inside async requests.
- **`authlib` / `python-jose`**: larger, or unmaintained with past CVEs.
- **Trusting the `email` claim without a verified flag**: lets users of multi-tenant
  providers impersonate others ("nOAuth").
- **Looking groups up in a directory**: more accurate, but one more system and
  credential; left for later.
- **A separate `X-API-Key` header for clients**: two ways to send a credential.
- **Defaulting to dev, or to secured with nothing configured**: the first is today's risk
  renamed; the second refuses every request with no hint.
