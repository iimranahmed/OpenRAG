# Writing a Connector

A connector turns a source system into a stream of `Document`s. It must:

1. Accept a `SourceConfig` in its constructor (`config.options`, `config.auth`).
2. Implement `async def fetch(self, since: str | None)`: an async generator yielding
   `Document`s changed since the cursor (or everything when `since` is `None`).
3. Implement `def cursor(self) -> str | None`: the value to persist after a sync so the
   next run is incremental.
4. Set each document's `acl` from the source's permissions. **Never default to
   `ACL(public=True)` for a source that has access control.**
5. Register itself with `@register(SourceType.X)` and be imported in
   `src/openrag/connectors/__init__.py`.
6. Implement `def skipped(self) -> list[SkippedFile]`: the items the last `fetch()` left
   out (e.g. binary or unreadable files), each with a `path` and a `reason`. Return `[]`
   if the connector never skips anything. The sync result reports them (ADR 0009).
7. If the source as a whole can't be synced (its folder, repository or server is missing,
   unreachable or misconfigured), raise
   `openrag.connectors.errors.SourceUnavailable(source, path, reason)` **before yielding
   any document**, so nothing is written. The API turns it into a 409 naming the source
   and what to fix; the CLI into exit status 1. Don't use it for single bad items, and
   don't treat a source that is merely empty as an error.

See `src/openrag/connectors/files.py` for a complete, minimal example, and
`tests/test_connectors.py` for how to test one.
