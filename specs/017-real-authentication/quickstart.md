# Quickstart: validating real authentication (spec 017)

## Automated

```bash
make lint && make test                 # unit + API suites (fake provider, no network)
make test-integration                  # pgvector: None user name, mapped groups
```

Covers every row of [contracts/auth-api.md](./contracts/auth-api.md) in both modes,
key rotation, refresh rate limiting, the 503 path, the log/response secret scan, and the
verification timing test (run three times in a row).

## Manual: a real OIDC provider (Keycloak in Docker)

1. Start Keycloak on port 8081 in dev mode; create realm `acme`, client `openrag`
   (audience mapper adding `openrag` to `aud`, group-membership mapper to a `groups`
   claim with full path off), users `alice@acme.test` (email verified, group `payments`)
   and `bob@acme.test` (no groups), and group `openrag-admins` with Alice in it.
2. `openrag.yaml`: `auth: {mode: secured, oidc: {issuer: http://localhost:8081/realms/acme,
   audience: openrag}, admin_group: openrag-admins}`, a files source restricted to group
   `payments`. Start the API.
3. Get tokens with the password grant for both users (test realm only).

| Check | Expected |
|---|---|
| `/v1/health` without a token | 200, `"auth": "secured"` |
| search without a token | 401 `Missing credentials` |
| search with `X-OpenRAG-User: alice@acme.test` only | 401 |
| sync as Alice | 200 |
| search as Alice / as Bob | Alice sees the payments documents; Bob sees none |
| sync or sources as Bob | 403 |
| Alice's token after it expires (short token lifetime) | 401 `Token expired` |
| stop Keycloak, restart the API, search with a token | 503 with `Retry-After` |
| restart Keycloak after rotating the realm keys; new token | 200 without restarting OpenRAG |

4. Upgrade check: an existing `openrag.yaml` without `auth` refuses to start with the
   message naming both options; adding `auth: {mode: dev}` restores today's behaviour and
   logs the dev-mode warning.
