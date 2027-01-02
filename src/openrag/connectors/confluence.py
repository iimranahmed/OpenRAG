"""Confluence connector. Not implemented yet; see the README roadmap."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

from openrag.connectors.registry import register
from openrag.core.config import SourceConfig
from openrag.core.models import Document, SkippedFile, SourceListing, SourceType


@register(SourceType.CONFLUENCE)
class ConfluenceConnector:
    def __init__(self, config: SourceConfig) -> None:
        self.name = config.name
        self.config = config

    async def fetch(self, since: str | None = None) -> AsyncIterator[Document]:
        raise NotImplementedError("Confluence connector is not implemented yet")
        yield  # pragma: no cover  (makes this an async generator)

    async def list_items(self) -> SourceListing:
        raise NotImplementedError("Confluence connector is not implemented yet")

    async def read(self, paths: Sequence[str]) -> AsyncIterator[Document]:
        raise NotImplementedError("Confluence connector is not implemented yet")
        yield  # pragma: no cover

    def cursor(self) -> str | None:
        return None

    def skipped(self) -> list[SkippedFile]:
        return []
