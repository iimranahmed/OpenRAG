"""Ingestion pipeline: connector -> chunker -> stores."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field

from openrag.core.config import SourceConfig
from openrag.core.interfaces import Chunker, ChunkStore, Connector
from openrag.core.models import Document, SkippedFile, SourceListing

log = logging.getLogger(__name__)

# The sync result lists at most this many skipped files; skipped_count is always the total
# (spec 002 FR-006). The log has one line per skipped file.
MAX_REPORTED_SKIPS = 50

# Raise this whenever a change means documents already indexed would now be indexed
# differently (new parser, chunking change, a file type no longer skipped, ...). Every
# source's stored cursor is then ignored once, so its next sync is a full one.
INDEXING_VERSION = 1


def source_settings(source: SourceConfig) -> str:
    """Fingerprint of what a source's cursor depends on (review of #36, item 1).

    Covers the source's type, options and access settings plus :data:`INDEXING_VERSION`,
    so changing ``path`` or ``include``, or upgrading OpenRAG's indexing, makes the next
    sync a full one. Credentials (``auth``) and schedules (``sync``) are left out: they
    don't change what gets indexed.
    """
    material = {
        "indexing_version": INDEXING_VERSION,
        "type": str(source.type),
        "options": source.options,
        "access": source.access.fingerprint() if source.access else None,
    }
    text = json.dumps(material, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class SyncResult:
    source: str
    documents: int = 0
    chunks: int = 0
    cursor: str | None = None
    skipped_count: int = 0
    skipped: list[SkippedFile] = field(default_factory=list)
    deleted: int = 0


async def _index(
    connector: Connector,
    chunker: Chunker,
    stores: Sequence[ChunkStore],
    document: Document,
    result: SyncResult,
) -> None:
    """Index one document, replacing whatever its id held before."""
    chunks = chunker.chunk(document)
    for store in stores:
        await store.delete_document(document.id)
        await store.upsert(chunks)
    result.documents += 1
    result.chunks += len(chunks)


async def _reconcile(
    connector: Connector,
    chunker: Chunker,
    stores: Sequence[ChunkStore],
    since: str | None,
    listing: SourceListing,
    result: SyncResult,
) -> int:
    """Bring the index in line with what the source has now (ADR 0015).

    One listing, then three rules:
    - an item that is present but not indexed yet (a rename keeps its mtime) is read and
      indexed now, so it never drops out of search;
    - an indexed id whose item is gone from the listing, and that is under no unlistable
      folder, is deleted;
    - an indexed id whose item is no longer present as readable text (binary, unparsed,
      unreadable) keeps its chunks unless the source's access changed: an old copy must
      never survive a restriction (Principle I), while a transient permission problem
      must not look like a deletion (the next sync could not bring it back).
    Returns the number of deleted documents.
    """
    prefix = f"{connector.name}:"
    known: set[str] = set()
    for store in stores:
        known |= await store.document_ids(prefix=prefix)

    unreadable_paths = {s.path for s in connector.skipped()}
    by_path = {item.path: item for item in listing.items}
    present: set[str] = set()
    for item in listing.items:
        if item.status != "present" or item.path in unreadable_paths:
            continue
        present.add(f"{prefix}{item.path}")
    unlistable = tuple(f"{prefix}{path}" for path in listing.unlistable)

    # Present at the source, not indexed yet: read them now (rename, restored file...).
    missing = sorted(present - known)
    if missing:
        async for document in connector.read([i.removeprefix(prefix) for i in missing]):
            await _index(connector, chunker, stores, document, result)

    access_changed = connector.access_changed(since)
    deleted = 0
    for document_id in sorted(known):
        listed = by_path.get(document_id.removeprefix(prefix))
        if listed is None:
            # Gone from the listing. Unknown (an unlistable folder) means keep.
            stale = not any(document_id.startswith(p) for p in unlistable)
        else:
            # Listed present but skipped while reading (a PDF that became a scan)
            # counts as not present too, so an access change still removes the copy.
            skipped_now = document_id.removeprefix(prefix) in unreadable_paths
            stale = (listed.status != "present" or skipped_now) and access_changed
        if stale:
            for store in stores:
                await store.delete_document(document_id)
            deleted += 1
    return deleted


async def ingest(
    connector: Connector, chunker: Chunker, stores: Sequence[ChunkStore], since: str | None = None
) -> SyncResult:
    """Run one sync for a connector. Re-ingesting a document replaces its old chunks.

    The connector's cursor is the fast path (it avoids reading unchanged files); the
    listing is the source of truth for what is still there (ADR 0015).
    """
    result = SyncResult(source=connector.name)
    # Listing first: a source that cannot be listed (a missing parser, a vanished root)
    # fails the sync before a single document is written (ADR 0015).
    listing = await connector.list_items()
    async for document in connector.fetch(since=since):
        await _index(connector, chunker, stores, document, result)
    result.deleted = await _reconcile(connector, chunker, stores, since, listing, result)
    result.cursor = connector.cursor()
    skipped = connector.skipped()
    result.skipped_count = len(skipped)
    result.skipped = skipped[:MAX_REPORTED_SKIPS]
    log.info(
        "synced %s: %d documents, %d chunks, %d skipped, %d deleted",
        result.source,
        result.documents,
        result.chunks,
        result.skipped_count,
        result.deleted,
    )
    return result
