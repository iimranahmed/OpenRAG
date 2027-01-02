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
   don't treat a source that is merely empty as an error. A remote source that stops
   responding part-way (retries exhausted) may raise it after documents were written,
   as long as each written document is complete and correctly permissioned; the stored
   cursor does not move, so the next sync redoes the range.
8. If the source has its own permission model, mirror it as ADR 0013 describes: match
   people by email and groups by name, never guess a grant you can't resolve (skip and
   report it with reason `permission_unresolved`), compute "both must hold" rules with
   `openrag.connectors.jira.access.intersect`, and withdraw earlier copies of items you
   now exclude by yielding an empty document with the same id. When the source stops
   showing you an item, so you cannot name it, set `replaces` on a document to a
   `DocumentSelector` (your source name, an id prefix, metadata values): `ingest()`
   deletes everything it matches before writing that document (ADR 0013 rule 5).
   Atlassian sources can
   reuse `openrag.connectors.atlassian` (HTTP client with retries and paging,
   identity lookups, ADF to text).

See `src/openrag/connectors/files.py` for a complete, minimal example, and
`tests/test_connectors.py` for how to test one.
