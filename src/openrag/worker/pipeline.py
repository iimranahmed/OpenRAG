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
    result.cursor = connector.cursor()
    log.info("synced %s: %d documents, %d chunks", result.source, result.documents, result.chunks)
    return result
