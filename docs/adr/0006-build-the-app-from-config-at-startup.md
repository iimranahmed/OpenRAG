# 0006. Build the API from config at startup (app factory)

- **Status:** Accepted
- **Date:** 2026-12-28
- **Related:** [PR #2](https://github.com/iimranahmed/OpenRAG/pull/2) (commit 3287063)

## Context

The API module originally built the application at import time
(`app = create_app()`), which loads `openrag.yaml`, connects to stores and reads
`.env`. Importing the module, from a test, the CLI or a tool, then failed whenever the
config couldn't be loaded, and import-time side effects made tests depend on the
working directory.

## Decision

We will build the API only through a factory, `openrag.api.app:create_app`, with no
module-level `app`. uvicorn runs it with `--factory` (Makefile, Dockerfile, the
`openrag serve` CLI). Stores are opened and closed in the app's lifespan. Config is
read once in `load_config()`: `${VAR}` references in `openrag.yaml` are expanded from
real environment variables, falling back to `./.env`, without writing to
`os.environ`.

## Consequences

- Importing any OpenRAG module has no side effects; tests build apps with their own
  config.
- An invalid config (bad YAML or values that fail validation) fails at server
  startup with a clear error, not at import.
- A **missing** config file is not an error: `load_config()` falls back to built-in
  defaults (in-memory stores, no sources). That keeps a first run simple, but a typo
  in an explicitly set `OPENRAG_CONFIG` path goes unnoticed: the API starts empty.
  Tracked in [#21](https://github.com/iimranahmed/OpenRAG/issues/21).
- Every entry point must use the factory form; `uvicorn openrag.api.app:app` no longer
  works.

## Alternatives considered

- **Module-level app with lazy config:** keeps the familiar `module:app` form, but
  hides the failure point and still needs global state.
- **Loading `.env` into `os.environ`:** what many tools do, but it leaks values into
  child processes and makes tests order-dependent.
