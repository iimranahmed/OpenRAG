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

See `src/openrag/connectors/files.py` for a complete, minimal example, and
`tests/test_connectors.py` for how to test one.
