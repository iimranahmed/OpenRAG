# Contract: `access` block for sources in `openrag.yaml`

The user-facing interface this feature adds. Applies to `type: files` and `type: git`.

## Schema

```yaml
sources:
  - type: files | git
    name: <string>
    options: { ... }            # unchanged
    access:                     # REQUIRED for files and git
      public: true | false      # optional, default false; YAML booleans only
      users: [<string>, ...]    # optional, default []
      groups: [<string>, ...]   # optional, default []
```

`access` must grant someone: `public: true`, or at least one user or group.

## Examples

```yaml
# Everyone can see it (explicit)
- type: files
  name: local-docs
  options: { path: ./docs }
  access: { public: true }

# Only the payments team and alice
- type: git
  name: payments-service
  options: { path: ~/code/payments-service, include: ["**/*.py", "**/*.md"] }
  access:
    groups: [payments]
    users: [alice]
```

## Startup errors

The system refuses to start (API, CLI) and lists every failing source. Messages name
the source and the fix; wording may vary but MUST contain the source name.

| Condition | Message (essence) |
|---|---|
| `access` missing on files/git | `Source 'NAME' (files) has no access settings. Add "access: {public: true}" or list users/groups.` |
| `access` grants no one | `Source 'NAME' (git): access grants no one. Set public: true or list users/groups.` |
| `access` on another type | `Source 'NAME' (jira): access settings are not supported; permissions come from the source system.` |
| Unknown key, wrong type, non-boolean `public`, empty name | standard validation error naming `sources.N.access.<field>` and source `NAME` |

## Behaviour

- Search (vector, keyword, hybrid) returns a source's content only to callers allowed
  by its `access` (public, listed user, or member of a listed group).
- Changing `access` and restarting: the next sync of that source re-applies access to
  all its content, including unchanged files (one full re-index of that source).
