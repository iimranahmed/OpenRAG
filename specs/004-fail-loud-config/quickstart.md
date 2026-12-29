# Quickstart: validating fail-loud configuration

**Contract**: [contracts/errors.md](./contracts/errors.md)

```bash
make lint typecheck && make test && make test-integration
```

Manual checks (local API on any free port):

1. Two sources named `docs` in a config → `OPENRAG_CONFIG=that.yaml make api` refuses,
   naming `docs`.
2. `OPENRAG_CONFIG=/tmp/typo.yaml make api` → refuses, naming `/tmp/typo.yaml`.
   `cd /tmp && openrag sources` (no `openrag.yaml`) → empty list, no error.
3. A files source with `path: /does/not/exist` → `POST /v1/sources/<name>/sync` → 409
   naming the source and path. Same for a git source pointing at a plain folder.
4. `openrag search "x" --path /does/not/exist` → exit 1 with the message.
