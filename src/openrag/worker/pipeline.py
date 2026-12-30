"""Ingestion pipeline: connector -> chunker -> stores."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field

from openrag.core.interfaces import Chunker, ChunkStore, Connector
from openrag.core.models import SkippedFile

log = logging.getLogger(__name__)

# The sync result lists at most this many skipped files; skipped_count is always the total
# (spec 002 FR-006). The log has one line per skipped file.
MAX_REPORTED_SKIPS = 50


@dataclass
class SyncResult:
    source: str
    documents: int = 0
    chunks: int = 0
    cursor: str | None = None
    skipped_count: int = 0
    skipped: list[SkippedFile] = field(default_factory=list)
    deleted: int = 0


async def _reconcile(
    connector: Connector, chunker: Chunker, stores: Sequence[ChunkStore], result: SyncResult
) -> None:
    """Reconcile the stores with the ids the source has now (spec 010, #6).

    - Ids under this source's name prefix that are no longer present are deleted.
    - Ids that are present but not indexed yet (a renamed file keeps its mtime, so an
      incremental fetch skips it) are emitted again, so a rename doesn't lose content.
    - A connector that cannot enumerate its source (no document_ids(), or None) triggers
      no deletions: unknown means keep (FR-004).
    - Ids under a folder that could not be listed are left alone (FR-003 review): a
      permission problem must not look like a mass deletion.
    - Only ids under this source's name prefix are considered, never another's.
    """
    present_method = getattr(connector, "document_ids", None)
    if present_method is None:
        return
    present = present_method()
    if present is None:
        return
    prefix = f"{connector.name}:"
    known: set[str] = set()
    for store in stores:
        known |= await store.document_ids(prefix=prefix)

    # Present at the source but not indexed: emit them (renamed files and the like).
    missing = sorted(present - known)
    if missing:
        emit = getattr(connector, "documents_for", None)
        if emit is not None:
            for document in emit(missing):
                chunks = chunker.chunk(document)
                for store in stores:
                    await store.delete_document(document.id)
                    await store.upsert(chunks)
                result.documents += 1
                result.chunks += len(chunks)

    # Indexed but no longer at the source: delete (unless under an unlisted folder).
    protected = getattr(connector, "unlisted_prefixes", None)
    guards = tuple(f"{connector.name}:{p}" for p in (protected() if protected else ()))
    stale = sorted(
        doc_id
        for doc_id in known - present
        if not any(doc_id.startswith(guard) for guard in guards)
    )
    for document_id in stale:
        for store in stores:
            await store.delete_document(document_id)
        result.deleted += 1
    if stale:
        log.info("removed %d deleted documents from %s", len(stale), result.source)


async def ingest(
    connector: Connector, chunker: Chunker, stores: Sequence[ChunkStore], since: str | None = None
) -> SyncResult:
    """Run one sync for a connector. Re-ingesting a document replaces its old chunks."""
    result = SyncResult(source=connector.name)
    async for document in connector.fetch(since=since):
        chunks = chunker.chunk(document)
        for store in stores:
            await store.delete_document(document.id)
            await store.upsert(chunks)
        result.documents += 1
        result.chunks += len(chunks)
    # Only after a successful fetch: a failed sync deletes nothing (FR-005).
    await _reconcile(connector, chunker, stores, result)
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
