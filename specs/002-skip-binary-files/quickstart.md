# Quickstart: validating binary and unreadable file handling

**Feature**: [spec.md](./spec.md) · **Contract**: [contracts/sync-result.md](./contracts/sync-result.md)

## Prerequisites

Checkout of `002-skip-binary-files`, `make install` done, Docker running.

## 1. Automated checks

```bash
make lint typecheck
make test
make test-integration     # includes the git-repo-with-a-PNG sync against real pgvector
```

## 2. A repository with binary files (US1, US2)

```bash
mkdir -p /tmp/binrepo && cd /tmp/binrepo && git init -q
printf '# Notes\n\nThe quokka ledger.\n' > notes.md
printf '\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' > logo.png
git add . && cd -
```

Add a source to `openrag.yaml`:
`- {type: git, name: binrepo, options: {path: /tmp/binrepo}, access: {public: true}}`,
start the API (`make api` or `make up` with the folder mounted), then:

```bash
curl -s -X POST localhost:8000/v1/sources/binrepo/sync
# → "documents": 1, "skipped_count": 1, "skipped": [{"path": "logo.png", "reason": "binary"}]
curl -s -X POST localhost:8000/v1/search -H 'Content-Type: application/json' -d '{"query":"quokka ledger"}'
# → notes.md is returned
```

The API log shows `source binrepo: skipped logo.png (binary)`.

## 3. This repository as a git source (SC-004)

Add `- {type: git, name: self, options: {path: .}, access: {public: true}}` and sync it;
it completes, with any non-text files listed under `skipped`.
