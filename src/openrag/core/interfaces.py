"""Extension points. Every backend (store, model, connector) implements one of these."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Protocol, runtime_checkable

from openrag.core.models import Chunk, Document, Principal, ScoredChunk, SkippedFile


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
