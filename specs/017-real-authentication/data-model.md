# Data model: Real authentication (spec 017)

No database or schema change. Everything below is configuration or in-memory state.

## AuthConfig (`auth` in `openrag.yaml`)

| Field | Type | Rules |
|---|---|---|
| `mode` | `"dev"` \| `"secured"` | Required. A config without `auth` refuses to start (R7). |
| `oidc` | `OIDCConfig` \| null | Only with `secured`. |
| `clients` | list of `ClientCredential` | Only with `secured`. Names unique. |
| `admin_group` | string \| null | Only with `secured`. Compared after `group_map`. |
| `group_map` | map of string → string or list of strings | Only with `secured`. Keys and values non-empty. |

Validation: `dev` with any other field → error naming the field. `secured` without `oidc`
and without `clients` → error. Errors name the field, never a secret value.

## OIDCConfig (`auth.oidc`)

| Field | Type | Default | Rules |
|---|---|---|---|
| `issuer` | URL | required | HTTPS, or `http://localhost` / `127.0.0.1`; compared exactly with the token's `iss` and the discovery document's `issuer`. |
| `audience` | string | required | Must be in the token's `aud`. |
| `jwks_url` | URL \| null | null | Skips discovery when set; same scheme rule. |
| `user_claim` | string | `email` | |
| `verified_claim` | string \| null | `email_verified` | `null` allowed only when `user_claim` is not `email` (R4). |
| `groups_claim` | string | `groups` | |
| `algorithms` | list | `[RS256, PS256, ES256]` | Subset of RS256/384/512, PS256/384/512, ES256/384/512; `none` and `HS*` refused. |
| `leeway_seconds` | int | 60 | 0–300. |
| `cache_seconds` | int | 3600 | ≥ 60. |
| `refresh_min_seconds` | int | 60 | ≥ 10. |

## ClientCredential (`auth.clients[]`)

| Field | Type | Rules |
|---|---|---|
| `name` | string | Required, unique, `[a-z0-9][a-z0-9_-]*`. Identity user name is `client:<name>`. |
| `secret_ref` | string | Name of the environment variable (or `.env` entry) holding the secret. Missing or shorter than 32 characters → startup error naming the client and the variable. |
| `groups` | set of strings | Used as given (no `group_map`). |
| `admin` | bool | Default false. |

## Principal (existing, `core/models.py`) — changed

| Field | Before | After |
|---|---|---|
| `user_id` | `str` | `str \| None`: verified user name, `client:<name>`, the dev header value, or `None` (matches no user ACL entry). |
| `groups` | `set[str]` | unchanged (after `group_map`). |
| `admin` | — | `bool`, default false. Dev mode: true. |
| `method` | — | `"dev"` \| `"oidc"` \| `"client"`, default `"dev"`. |

`ACL.allows` and every store treat `user_id is None` as "no user entry matches".

## KeySet (in memory, per app)

`kid → public key`, `fetched_at`, `last_refresh_attempt`. Refreshed per R2. Not persisted.

## Caller resolution (state flow)

```text
request ─┬─ mode dev ───────────────► Principal(dev headers, admin=True, method=dev)
         └─ mode secured
              ├─ no Authorization: Bearer ─────────► 401 missing credentials
              ├─ JWT-shaped ─ oidc configured? ─ no ─► 401 malformed token
              │                └─ yes ─ keys ─ unavailable ─► 503
              │                          └─ verify ─ fail ─► 401 <reason>
              │                                   └─ ok ─► Principal(method=oidc)
              └─ other ─ matches a client? ─ no ──► 401 unknown client credential
                                  └─ yes ───────────► Principal(method=client)
admin endpoints: Principal.admin false ─► 403
```
