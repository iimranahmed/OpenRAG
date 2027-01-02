"""Ingestion pipeline: connector -> chunker -> stores."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from openrag.core.config import SourceConfig
from openrag.core.interfaces import Chunker, ChunkStore, Connector
from openrag.core.models import SkippedFile

log = logging.getLogger(__name__)

# The sync result lists at most this many skipped files; skipped_count is always the total
# (spec 002 FR-006). The log has one line per skipped file.
MAX_REPORTED_SKIPS = 50

# Raise this whenever a change means documents already indexed would now be indexed
# differently (new parser, chunking change, a file type no longer skipped, ...). Every
# source's stored cursor is then ignored once, so its next sync is a full one.
INDEXING_VERSION = 1

# `auth` keys that name the account a source syncs as; never a secret or its variable.
ACCOUNT_KEYS = ("type", "email", "username")


def source_settings(source: SourceConfig) -> str:
    """Fingerprint of what a source's cursor depends on (review of #36, item 1).

    Covers the source's type, options and access settings plus :data:`INDEXING_VERSION`,
    so changing ``path`` or ``include``, or upgrading OpenRAG's indexing, makes the next
    sync a full one. It also covers the account a source syncs as (``auth`` keys in
    :data:`ACCOUNT_KEYS`, e.g. Jira's ``email``): another account can see other content
    (Tushar's review of #36). Secrets, and the variables naming them, are left out, and
    so are schedules (``sync``): they don't change what gets indexed.
    """
    material: dict[str, Any] = {
        "indexing_version": INDEXING_VERSION,
        "type": str(source.type),
        "options": source.options,
        "access": source.access.fingerprint() if source.access else None,
    }
    account = {
        key: str(source.auth[key]).strip().lower()
        for key in ACCOUNT_KEYS
        if source.auth.get(key) not in (None, "")
    }
    if account:  # only when present, so sources without one keep their fingerprint
        material["account"] = account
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


async def ingest(
    connector: Connector, chunker: Chunker, stores: Sequence[ChunkStore], since: str | None = None
) -> SyncResult:
    """Run one sync for a connector. Re-ingesting a document replaces its old chunks."""
    result = SyncResult(source=connector.name)
    async for document in connector.fetch(since=since):
        replaces = document.replaces
        if replaces is not None and replaces.source_name != connector.name:
            raise ValueError(
                f"connector {connector.name} tried to replace documents of source "
                f"{replaces.source_name}"
            )
        chunks = chunker.chunk(document)
        for store in stores:
            if replaces is not None:
                await store.delete_matching(replaces)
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
