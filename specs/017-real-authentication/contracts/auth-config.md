# Contract: `auth` configuration (spec 017)

Field rules are in [data-model.md](../data-model.md). Examples:

```yaml
# Local development (openrag.yaml.example): identity from X-OpenRAG-* headers, unverified.
auth:
  mode: dev
```

```yaml
# A shared deployment with an OIDC provider and one service client.
auth:
  mode: secured
  oidc:
    issuer: https://login.example.com/realms/acme
    audience: openrag
  admin_group: openrag-admins
  group_map:
    "Payments Team": payments
  clients:
    - name: support-bot
      secret_ref: OPENRAG_CLIENT_SUPPORT_BOT   # the secret itself lives in .env
      groups: [support]
```

```yaml
# Microsoft Entra ID: upn is tenant-verified; email is not.
auth:
  mode: secured
  oidc:
    issuer: https://login.microsoftonline.com/<tenant-id>/v2.0
    audience: api://openrag
    user_claim: upn
    verified_claim: null
```

## Startup errors (examples of exact wording belong to the implementation; each names the field)

- no `auth`: "Set auth.mode: dev for local use (identities are NOT verified), or
  auth.mode: secured with auth.oidc and/or auth.clients. See README › Authentication."
- `mode: dev` with `oidc`/`clients`/`admin_group`/`group_map`.
- `mode: secured` with neither `oidc` nor `clients`.
- `verified_claim: null` with `user_claim: email`.
- a client whose `secret_ref` variable is missing or shorter than 32 characters.
- `issuer`/`jwks_url` not HTTPS (except localhost); an algorithm outside the allowed set.
