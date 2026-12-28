"""Indexes text files from a local directory."""

from __future__ import annotations

import mimetypes
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

from openrag.connectors.registry import register
from openrag.core.config import SourceConfig
from openrag.core.models import Document, SourceType

DEFAULT_INCLUDE = ["**/*.md", "**/*.txt", "**/*.rst"]


@register(SourceType.FILES)
class FilesConnector:
    source_type = SourceType.FILES

    def __init__(self, config: SourceConfig) -> None:
        self.name = config.name
        self.root = Path(config.options["path"]).expanduser().resolve()
        self.include: list[str] = config.options.get("include", DEFAULT_INCLUDE)
        # Every document gets the source's configured access (spec 001, ADR 0008).
        # SourceConfig validation guarantees it is set and grants someone.
        if config.access is None:
            raise ValueError(f"Source '{config.name}' has no access settings")
        self.access = config.access
        self.acl = config.access.to_acl()
        self._cursor: str | None = None

    def _paths(self) -> list[Path]:
        seen: set[Path] = set()
        for pattern in self.include:
            seen.update(p for p in self.root.glob(pattern) if p.is_file())
        return sorted(seen)

    async def fetch(self, since: str | None = None) -> AsyncIterator[Document]:
        since_ts = float(since) if since else 0.0
        latest = since_ts
        for path in self._paths():
            mtime = path.stat().st_mtime
            if mtime <= since_ts:
                continue
            latest = max(latest, mtime)
            rel = path.relative_to(self.root).as_posix()
            yield Document(
                id=f"{self.name}:{rel}",
                source=self.source_type,
                source_name=self.name,
                title=rel,
                content=path.read_text(encoding="utf-8", errors="replace"),
                url=path.as_uri(),
                mime_type=mimetypes.guess_type(path.name)[0] or "text/plain",
                metadata={"path": rel},
                acl=self.acl.model_copy(deep=True),
                updated_at=datetime.fromtimestamp(mtime, UTC),
            )
        self._cursor = str(latest)

    def cursor(self) -> str | None:
        return self._cursor
