"""Ingestion pipeline: connector -> chunker -> stores."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from openrag.core.interfaces import Chunker, ChunkStore, Connector

log = logging.getLogger(__name__)


@dataclass
class SyncResult:
    source: str
    documents: int = 0
    chunks: int = 0
    cursor: str | None = None
    deleted: int = 0


async def _delete_missing(
    connector: Connector, stores: Sequence[ChunkStore], result: SyncResult
) -> None:
    """Remove chunks of documents the source no longer has (spec 010, #6).

    A connector that cannot enumerate its source (no document_ids(), or None) triggers
    no deletions: unknown means keep (FR-004). Only ids under this source's name prefix
    are considered, so a sync never touches another source's content (FR-003).
    """
    present = getattr(connector, "document_ids", None)
    if present is None:
        return
    current = present()
    if current is None:
        return
    prefix = f"{connector.name}:"
    known: set[str] = set()
    for store in stores:
        known |= await store.document_ids(prefix=prefix)
    stale = sorted(known - current)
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
    await _delete_missing(connector, stores, result)
    result.cursor = connector.cursor()
    log.info(
        "synced %s: %d documents, %d chunks, %d deleted",
        result.source,
        result.documents,
        result.chunks,
        result.deleted,
    )
    return result
