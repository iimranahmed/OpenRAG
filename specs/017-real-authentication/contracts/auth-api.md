# Contract: API authentication (spec 017)

Applies to every endpoint under `/v1` except `GET /v1/health`.

## Request

| Mode | How the caller is identified |
|---|---|
| `dev` | `X-OpenRAG-User` (default `anonymous`) and `X-OpenRAG-Groups` (comma-separated), as before. Every caller is an administrator. |
| `secured` | `Authorization: Bearer <token-or-client-secret>`. `X-OpenRAG-User` / `X-OpenRAG-Groups` are ignored. |

## Endpoints

| Endpoint | `dev` | `secured`: who may call |
|---|---|---|
| `GET /v1/health` | open | open |
| `POST /v1/search`, `POST /v1/query`, `GET /v1/documents/{id}` | header identity | any authenticated caller; results filtered by its identity exactly as before |
| `GET /v1/sources`, `POST /v1/sources/{name}/sync` | open | administrators only |

## Responses added

| Status | When | Body `detail` | Headers |
|---|---|---|---|
| 401 | no or unusable credentials | one of: `Missing credentials`, `Malformed token`, `Invalid token signature`, `Token expired`, `Token not yet valid`, `Wrong token issuer`, `Wrong token audience`, `Unknown signing key`, `Unknown client credential` | `WWW-Authenticate: Bearer realm="openrag", error="invalid_token", error_description="<detail>"` (`error` omitted for `Missing credentials`) |
| 403 | authenticated, not an administrator, on an admin endpoint | `Administrator access required` | |
| 503 | the provider's signing keys can't be fetched | `Identity provider unavailable; try again shortly` | `Retry-After: 30` |

Authentication runs before the endpoint's own validation and work: an unauthenticated
sync of an unknown source is 401, not 404.

## `GET /v1/health`

Gains `"auth": "dev" | "secured"`. Existing fields unchanged.

## Never

- Tokens, client secrets or their hashes in any response, log line or error.
- A different response for "this document exists but you can't see it" (unchanged: 404).
