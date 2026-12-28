"""Confluence connector. Not implemented yet; see the README roadmap."""

from __future__ import annotations

from collections.abc import AsyncIterator

from openrag.connectors.registry import register
from openrag.core.config import SourceConfig
from openrag.core.models import Document, SkippedFile, SourceType


@register(SourceType.CONFLUENCE)
class ConfluenceConnector:
    def __init__(self, config: SourceConfig) -> None:
        self.name = config.name
        self.config = config

    async def fetch(self, since: str | None = None) -> AsyncIterator[Document]:
        raise NotImplementedError("Confluence connector is not implemented yet")
        yield  # pragma: no cover  (makes this an async generator)

    def cursor(self) -> str | None:
        return None

    def skipped(self) -> list[SkippedFile]:
        return []
