# Quickstart: validate the settings-applied warning

Prerequisites: `make up` (API + Postgres, see deploy/), a `files` source named `ledger`
in `openrag.yaml` with `access: {public: true}`.

1. **Baseline**: `curl -XPOST localhost:8000/v1/sources/ledger/sync`, then
   `curl localhost:8000/v1/sources` → `ledger` has `settings_applied: true`.
   `docker compose restart api` → no warning for `ledger` in `docker compose logs api`.
2. **Access changed (US1, US2)**: set `access: {groups: [payments]}`, restart the API.
   The log has `Source 'ledger': settings (including access) changed since its last
   sync …`. `GET /v1/sources` → `settings_applied: false`.
3. **Sync clears it**: sync `ledger` → the next `GET /v1/sources` shows
   `settings_applied: true` without a restart; restart → no warning.
4. **No recorded sync**: add a second source and restart → "no sync is recorded" warning
   and `settings_applied: false`, `last_sync: null` for it.
5. **Tests**: `make test` (unit) and `make test-integration` (real pgvector). Contract:
   [contracts/sources-api.md](contracts/sources-api.md).
