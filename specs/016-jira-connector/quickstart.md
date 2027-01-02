# Quickstart: validating the Jira connector

## 1. Automated (no Jira needed)

```bash
make test                      # unit tests, including the simulated Jira
make test-integration          # pgvector: permission enforcement end to end
```

What proves the feature (test names indicative):

| Scenario | Test file | Spec |
|---|---|---|
| Issues searchable with key, title, link; comments searchable | `tests/test_jira_connector.py` | US1 1, 3 |
| Links/parent/sub-tasks recorded as metadata, not copied | `tests/test_jira_connector.py` | US1 4 |
| Outsider gets no PAY content via vector, keyword, hybrid and `/v1/query` | `tests/test_jira_permissions.py`, `tests/test_pgvector.py` | US1 2, SC-001 |
| Security level and restricted comment hidden from non-members | `tests/test_jira_permissions.py`, `tests/test_pgvector.py` | US2 1–2 |
| Unresolved grants skipped and reported, never public | `tests/test_jira_permissions.py` | US2 3, FR-009 |
| Intersection rule never widens access (property test) | `tests/test_jira_access.py` | FR-008 |
| Incremental: only changed issues fetched; `full=true`; failure keeps cursor | `tests/test_jira_connector.py` | US3 |
| Permission change re-indexes the source | `tests/test_jira_connector.py` | US3 2, SC-003 |
| Misconfiguration errors (409) and config validation | `tests/test_jira_connector.py`, `tests/test_config.py` | US4, FR-002 |
| 429 with `Retry-After` retried; exhausted → 409, cursor unchanged | `tests/test_jira_connector.py` | FR-016 |
| Token never in logs or errors | `tests/test_jira_connector.py` | FR-003 |

The simulated Jira (`tests/fake_jira.py`) is an `httpx.MockTransport` serving the
endpoints in [research.md](research.md) from an in-memory model of projects, issues,
comments, schemes, roles, levels, groups and users, with `nextPageToken` paging and
injectable 401/403/404/429/5xx responses.

## 2. Manual check against a real Jira Cloud site (optional)

Prerequisites: a Jira Cloud site with a company-managed project, an account with the
"Administer Jira" global permission, and an API token
(<https://id.atlassian.com/manage-profile/security/api-tokens>).

```bash
export JIRA_TOKEN=...          # never commit it
```

Add the source from [contracts/config.md](contracts/config.md) to `openrag.yaml`, then:

```bash
make up                                   # or run the API locally
curl -X POST localhost:8000/v1/sources/payments-jira/sync
curl -X POST localhost:8000/v1/search -H 'content-type: application/json' \
  -H 'X-OpenRAG-User: you@example.com' -H 'X-OpenRAG-Groups: jira-software-users' \
  -d '{"query": "text from an issue you can see"}'
```

Expected: the sync returns 200 with `documents` > 0; searching as a user who can browse
the issue in Jira finds it, with a `/browse/KEY` link; the same search with a user and
groups that cannot browse it in Jira returns nothing from it. Put an issue under a
security level and sync again: only the level's members (who can also browse the
project) find it.
