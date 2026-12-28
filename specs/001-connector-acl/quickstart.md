# Quickstart: validating per-source access

**Feature**: [spec.md](./spec.md) · **Contract**: [contracts/source-access-config.md](./contracts/source-access-config.md)

## Prerequisites

- Repository checked out on `001-connector-acl`, `make install` done.
- Docker running (integration tests start their own pgvector container on port 55432).

## 1. Automated checks

```bash
make lint typecheck
make test                                   # unit tests, in-memory stores
make test-integration                       # starts pgvector, runs all tests, stops it
```

Expected: all pass, including the new tests for FR-001…FR-010 (config validation,
connector ACLs, cursor fingerprint, and vector / keyword / hybrid visibility against
real Postgres).

## 2. Startup refuses a source without access (US2)

Add to `openrag.yaml`: `- {type: files, name: private-notes, options: {path: ./docs}}`,
then `make api`. **Expected**: startup fails with an error naming `private-notes` and
explaining how to set access. Add `access: {groups: [eng]}` → it starts.

## 3. Restricted source is invisible to outsiders (US1)

With `local-docs` set to `access: {groups: [eng]}`, start the API, then:

```bash
curl -X POST localhost:8000/v1/sources/local-docs/sync
curl -s -X POST localhost:8000/v1/search -H 'Content-Type: application/json' \
     -H 'X-OpenRAG-User: alice' -H 'X-OpenRAG-Groups: eng' -d '{"query":"connector"}'   # results
curl -s -X POST localhost:8000/v1/search -H 'Content-Type: application/json' \
     -H 'X-OpenRAG-User: bob' -d '{"query":"connector"}'                                # []
```

## 4. Access change reaches unchanged files (US3)

Change `local-docs` to `access: {public: true}`, restart, sync again **without editing
any file**, and repeat bob's search. **Expected**: bob now gets results.

## 5. Upgrade check

Existing local `openrag.yaml` files need `access:` on every files/git source before
running the new version (see README upgrade notes).
