"""Ingestion pipeline: connector -> chunker -> stores."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from openrag.core.config import SourceConfig
from openrag.core.interfaces import Chunker, ChunkStore, Connector, SyncState
from openrag.core.models import SkippedFile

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


def settings_applied(source: SourceConfig, state: SyncState | None) -> bool:
    """Whether the source's last successful sync used its current settings (spec 018).

    The same comparison decides whether a sync may continue from the stored cursor, so
    "applied" and "the next sync is incremental" never disagree. No recorded sync, or one
    recorded without settings, counts as not applied.
    """
    return state is not None and state.settings == source_settings(source)


def unapplied_sources(
    sources: Sequence[SourceConfig], states: Mapping[str, SyncState]
) -> list[tuple[SourceConfig, SyncState | None]]:
    """Configured sources whose settings aren't applied yet, with their stored state."""
    pending = ((s, states.get(s.name)) for s in sources)
    return [(s, st) for s, st in pending if not settings_applied(s, st)]


def unapplied_warning(source: SourceConfig, state: SyncState | None) -> str:
    """The startup warning for a source whose settings aren't applied (spec 018).

    Names the source, why and the fix; never the fingerprint or the access values.
    """
    settings = "settings (including access)" if source.access else "settings"
    old = "access" if source.access else "settings"
    fix = f"Sync it: POST /v1/sources/{source.name}/sync"
    if state is None or state.settings is None:
        return (
            f"Source '{source.name}': no sync is recorded for it; content indexed earlier "
            f"(e.g. by an older version) may not reflect its current {settings}. {fix}"
        )
    at = f" at {state.synced_at.isoformat()}" if state.synced_at else ""
    return (
        f"Source '{source.name}': {settings} changed since its last sync{at}; "
        f"content indexed before may still have the old {old}. {fix}"
    )


@dataclass
class SyncResult:
    source: str
    documents: int = 0
    chunks: int = 0
    cursor: str | None = None
    skipped_count: int = 0
    skipped: list[SkippedFile] = field(default_factory=list)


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
    skipped = connector.skipped()
    result.skipped_count = len(skipped)
    result.skipped = skipped[:MAX_REPORTED_SKIPS]
    log.info(
        "synced %s: %d documents, %d chunks, %d skipped",
        result.source,
        result.documents,
        result.chunks,
        result.skipped_count,
    )
    return result
