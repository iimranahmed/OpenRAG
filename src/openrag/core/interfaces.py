"""Extension points. Every backend (store, model, connector) implements one of these."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from openrag.core.models import (
    Chunk,
    Document,
    Principal,
    ScoredChunk,
    SkippedFile,
    SourceListing,
)


@runtime_checkable
class Connector(Protocol):
    """Pulls documents out of a source system."""

    name: str

    def fetch(self, since: str | None = None) -> AsyncIterator[Document]:
        """Yield documents changed since the given sync cursor (all if None)."""
        ...

    def cursor(self) -> str | None:
        """Cursor to persist after a successful sync, for incremental runs."""
        ...

    def skipped(self) -> list[SkippedFile]:
        """Items the last fetch() left out (e.g. binary or unreadable files), with why."""
        ...

    async def list_items(self) -> SourceListing:
        """Every item this source includes and whether it can be indexed (ADR 0015).

        Walks the source once and reads no content: the pipeline compares the listing
        with the index to decide what to read and what to delete.
        """
        ...

    def read(self, paths: Sequence[str]) -> AsyncIterator[Document]:
        """Documents for the given paths, through the same reader/parser as fetch()."""
        ...

    def access_changed(self, since: str | None) -> bool:
        """Whether the stored cursor was made with other access settings (or none).

        When true, the source's ACLs must be re-applied to every indexed item and an
        item that can no longer be read must lose its old copy (ADR 0015).
        """
        ...


class Chunker(Protocol):
    def chunk(self, document: Document) -> list[Chunk]: ...


class Embedder(Protocol):
    dimensions: int
    # Which model makes the vectors ("hash", or "<provider>/<model>"). Stores record it so a
    # model change is detected (spec 005). Server address and keys are not part of it.
    identity: str

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class Searcher(Protocol):
    """Anything that returns ranked, permission-filtered chunks for a query."""

    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        """``sources`` limits results to those source names, in the store's query like
        permissions, so a small source isn't crowded out by a big one."""
        ...


class ChunkStore(Searcher, Protocol):
    """A writable, searchable index (vector or keyword) of chunks."""

    async def upsert(self, chunks: Sequence[Chunk]) -> None: ...

    async def delete_document(self, document_id: str) -> None: ...

    async def document_ids(self, prefix: str = "") -> set[str]:
        """Distinct document ids held, optionally only those starting with `prefix`."""
        ...

    async def document_chunks(self, document_id: str, principal: Principal) -> list[Chunk]:
        """Chunks of one document the principal may see, ordered by position (spec 013)."""
        ...

    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]: ...


class Reranker(Protocol):
    async def rerank(
        self, query: str, chunks: Sequence[ScoredChunk], top_k: int
    ) -> list[ScoredChunk]: ...


class LLM(Protocol):
    async def complete(self, system: str, prompt: str) -> str: ...


@dataclass(frozen=True)
class SyncState:
    """Where a source's last successful sync stopped, and what it did (spec 006).

    ``cursor`` is opaque: each connector decides its format. ``synced_at`` is set by the
    store when saving (the database clock for Postgres), not by the caller.
    """

    source: str
    cursor: str | None
    documents: int = 0
    chunks: int = 0
    skipped: int = 0
    synced_at: datetime | None = None
    # What the cursor was produced from: the source's type, options and access, plus
    # the indexing version. A different value means the cursor no longer describes
    # what is indexed, so the next sync is a full one (review of #36).
    settings: str | None = None


class SyncInProgress(RuntimeError):
    """Another sync of the same source is running (on any instance sharing the index)."""


class SyncInterrupted(RuntimeError):
    """The sync ran, but its position couldn't be saved safely: the lock was lost or
    the index was rebuilt meanwhile. The previous position stays; run the sync again."""


class SyncLease(Protocol):
    """One sync's hold on a source. Saving goes through it, so a sync that lost its
    lock, or whose index was rebuilt, can't overwrite newer state."""

    async def save(self, state: SyncState) -> SyncState:
        """Replace the source's state; returns it with ``synced_at`` filled in.

        Raises :class:`SyncInterrupted` if the state can no longer be saved safely.
        """
        ...


class SyncStateStore(Protocol):
    """Sync state for one index. Lives as long as the index: rebuilding it resets the state."""

    async def get(self, source: str) -> SyncState | None: ...

    async def all(self) -> dict[str, SyncState]: ...

    def lock(self, source: str) -> AbstractAsyncContextManager[SyncLease]:
        """Held for one sync; raises :class:`SyncInProgress` if the source is locked."""
        ...
