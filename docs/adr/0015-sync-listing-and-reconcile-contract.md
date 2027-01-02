# 0015. A sync lists its source once and reconciles against the index

- **Status:** Proposed
- **Date:** 2027-01-02
- **Related:** [#6](https://github.com/iimranahmed/OpenRAG/issues/6), [#9](https://github.com/iimranahmed/OpenRAG/issues/9), PRs [#40](https://github.com/iimranahmed/OpenRAG/pull/40) and [#41](https://github.com/iimranahmed/OpenRAG/pull/41), [ADR 0009](0009-connectors-skip-and-report.md), [ADR 0011](0011-persist-sync-state-with-the-index.md)

## Context

ADR 0009 made a connector skip items it cannot index and report them through
`skipped()`. It also left a hole, recorded in its own Consequences: content indexed from
a file that later became binary or unreadable stays in the index until stale-content
removal exists (#6). While permissions live on the document, that is not only stale
content, it is an access leak: a source restricted to `hr` after one of its files went
binary still shows that file's old text to everyone.

#6 and #9 were built as two pull requests, and each one invented the hook it needed:

- #40 added `document_ids()`, `unlisted_prefixes()` and `documents_for()` to the files
  connector, found by the pipeline with `getattr`, plus a `document_ids(prefix=)` method
  on every store.
- #41 added `skipped_ids()` to the PDF parser the same way.

The design review of both (2027-01-01) found the same problems, and reproduced them:

- **The hooks are untyped and invisible.** `getattr(connector, "documents_for", None)`
  means a connector that forgets a hook silently loses a behaviour, and nothing in the
  `Connector` protocol says the hook exists.
- **One rule, three gaps.** A file that becomes binary or unreadable keeps its old text
  and its old access (Principle I). #41 covers it for PDFs only; the same rule has to
  cover every item type.
- **Two hooks disagree.** Merged together, #40's `documents_for` reads files without the
  PDF parser, so a scan or a renamed PDF is indexed as raw `%PDF-1.4 ...` bytes.
- **Three listings per sync.** Each sync walks the tree in `fetch()`, again in
  `document_ids()`, again in `documents_for()`, re-reads files it has already read, and
  reports some skips twice. A sync with no changes still does that work.
- **The PDF parser cannot be checked up front.** #41's own review found a missing `pdf`
  extra failing after earlier documents were already written.

## Decision

**A sync is one listing, then a reconcile. The connector lists; the pipeline decides.**

### The connector protocol (typed, in `core/interfaces.py`)

`Connector` gains three members, all required, no `getattr`:

```python
class ListedItem:
    path: str                      # relative, "/"-separated, shown to operators
    status: Literal["present", "binary", "unparsed", "unreadable"]
    unlisted_under: bool = False   # under a folder that could not be listed

class SourceListing(Protocol):
    items: Sequence[ListedItem]
    unlistable: Sequence[str]      # folders that could not be listed at all

async def fetch(self, since: str | None) -> AsyncIterator[Document]: ...
async def list_items(self) -> SourceListing: ...
async def read(self, paths: Sequence[str]) -> AsyncIterator[Document]: ...
```

- `list_items()` walks the source **once** and says, for every item the source
  includes, whether it is `present`, `binary`, `unparsed` (a type no parser handles
  yet, e.g. PDF before #9 or DOCX after it), or `unreadable` (permissions), and which
  folders could not be listed. It answers from names and sizes only: it reads no
  content and builds no `Document`.
- `read(paths)` produces the `Document` for paths the pipeline decided to index, using
  the **same** reader and parser as `fetch()`. This is the single place a file is read;
  #41's PDF parser plugs in here and nothing else.
- `fetch(since)` stays, for the fast path: it may still use the cursor and mtimes to
  avoid reading unchanged files. It is an optimisation, not a source of truth.

### The pipeline (worker/pipeline.py)

`ingest()` does, in order:

1. `listing = await connector.list_items()`. A listing failure fails the sync, nothing
   is written or deleted.
2. Read the indexed ids for this source (`ChunkStore.document_ids(prefix=)`).
3. For each item:
   - `present` and new or changed → index it (`read`).
   - `present` and unchanged, and the source's `access` fingerprint changed → delete its
     chunks, then index it (re-applies access; the old copy never survives a narrowing).
   - `present` and unchanged → leave it alone.
   - `binary`, `unparsed` or `unreadable` → **delete its chunks** if the source's access
     fingerprint changed or the item is no longer present; otherwise keep them and keep
     skipping it (a permission problem is not a deletion).
4. Indexed ids under no listed folder and under no `unlistable` folder → delete them.

`unlistable` folders are excluded from step 4's deletions: a folder that could not be
listed is unknown, and unknown means keep.

`sync` keeps its current guarantees: a failed sync writes nothing (the listing happens
first), and the cursor is stored only after the reconcile succeeds.

### Stores

`ChunkStore.document_ids(prefix: str = "") -> set[str]` becomes a required protocol
member (it exists on all three stores today as #40 added it) and is the only store
addition this contract needs.

## Consequences

- One listing per sync, one read per changed file, one place that decides deletion.
- Access tightening covers every item type, including a file that went binary or
  unreadable, instead of one type per pull request.
- A missing parser is caught at listing time, before anything is written.
- #40 becomes "implement the listing for files" and #41 becomes "implement a PDF parser
  behind `read()`"; neither adds a hook again.
- `Connector` implementations must implement `list_items` and `read`. Jira and the
  other remote connectors list from their API and read documents from it, which is a
  richer listing than a folder walk but the same shape.
- ADR 0009's consequence ("content indexed from a file that later became binary or
  unreadable stays until #6") is superseded by this decision.
- The listing is O(items) in the source; for a folder that is one `os.walk`. For a
  remote connector it is the same request `fetch` already made.

## Alternatives considered

- **Keep per-feature hooks (`document_ids`, `documents_for`, `skipped_ids`)** — what the
  two pull requests did; untyped, three listings per sync, and the gaps above.
- **Let connectors reconcile themselves** — every connector would re-implement the
  delete/keep rule and could disagree with the others; the rule is a property of the
  index, not of a source system.
- **Delete everything not in the listing, always** — a permission problem or a missing
  parser would look like a mass deletion.
- **Delete on any skip (including `unreadable`)** — a transient permission error would
  drop content that is still there, and the next incremental sync would not bring it
  back because its mtime did not change.
