# Contract: Jira source configuration

Part of `openrag.yaml` → `sources[]`. Validated when the configuration is loaded (API
startup, CLI); any error stops loading and names the source.

```yaml
- type: jira
  name: payments-jira
  options:
    url: https://your-domain.atlassian.net
    projects: [PAY, CORE]
    logged_in_group: staff          # optional
  auth:
    type: api_token
    email: openrag-bot@example.com
    secret_ref: JIRA_TOKEN          # environment variable with the API token
```

Field rules: [data-model.md](../data-model.md) `JiraOptions`, `JiraAuth`.

## Load-time errors (examples)

| Config problem | Message (prefix `Source 'payments-jira': `) |
|---|---|
| no `options.url` | `options.url: Field required` |
| `url: http://…` or with a path | `options.url: must be an https:// site URL with no path, e.g. https://your-domain.atlassian.net` |
| `projects: []` / missing | `options.projects: list at least one Jira project key` |
| `projects: [pay]` | `options.projects: 'pay' is not a Jira project key (e.g. PAY)` |
| unknown key in `options` / `auth` | `options.<key>: Extra inputs are not permitted` |
| `auth` missing or `auth.type` not `api_token` | `auth.type: only api_token is supported (Jira Cloud)` |
| `auth.email` / `auth.secret_ref` missing | `auth.<field>: Field required` |
| `access:` given | `Source 'payments-jira' (jira): access settings are not supported; permissions come from the source system.` (unchanged) |

The token's environment variable is not read at load time; see
[sync.md](sync.md) for sync-time errors.
