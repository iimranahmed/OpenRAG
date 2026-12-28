"""Indexes text files from a local directory."""

from __future__ import annotations

import logging
import mimetypes
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from openrag.connectors.errors import SourceUnavailable
from openrag.connectors.registry import register
from openrag.core.config import SourceConfig
from openrag.core.models import Document, SkippedFile, SourceType

log = logging.getLogger(__name__)

DEFAULT_INCLUDE = ["**/*.md", "**/*.txt", "**/*.rst"]
_ACCESS_TAG = "|access="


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
        self._skipped: list[SkippedFile] = []

    def _check_root(self) -> None:
        """Fail clearly if the source folder can't be synced (spec 004 FR-004)."""
        if not self.root.exists():
            raise SourceUnavailable(self.name, self.root, "does not exist")
        if not self.root.is_dir():
            raise SourceUnavailable(self.name, self.root, "is not a folder")
        if not os.access(self.root, os.R_OK | os.X_OK):
            raise SourceUnavailable(self.name, self.root, "cannot be read")

    def _paths(self) -> list[Path]:
        seen: set[Path] = set()
        try:
            for pattern in self.include:
                seen.update(p for p in self.root.glob(pattern) if p.is_file())
        except PermissionError:
            raise SourceUnavailable(self.name, self.root, "cannot be read") from None
        return sorted(seen)

    def _since_timestamp(self, since: str | None) -> float:
        """Timestamp to sync from, or 0.0 (everything) if access changed since `since`.

        Cursors look like ``<mtime>|access=<fingerprint>``. A different fingerprint, or a
        cursor from before access settings existed (no fingerprint), means documents
        already indexed may carry other access rules, so every file is emitted again
        (spec 001 FR-007; data-model.md Sync cursor).
        """
        if not since:
            return 0.0
        mtime, tag, fingerprint = since.partition(_ACCESS_TAG)
        if not tag or fingerprint != self.access.fingerprint():
            return 0.0
        return float(mtime)

    def _skip(self, rel: str, reason: Literal["binary", "unreadable"], detail: str = "") -> None:
        self._skipped.append(SkippedFile(path=rel, reason=reason))
        log.warning("source %s: skipped %s (%s)%s", self.name, rel, reason, detail)

    async def fetch(self, since: str | None = None) -> AsyncIterator[Document]:
        self._check_root()  # before yielding anything: a failed sync writes nothing
        since_ts = self._since_timestamp(since)
        latest = since_ts
        self._skipped = []
        for path in self._paths():
            rel = path.relative_to(self.root).as_posix()
            # One bad file never fails the sync (spec 002 FR-003/FR-004, research R3).
            # An unreadable file doesn't advance the cursor, so it's retried next time:
            # fixing its permissions doesn't change its mtime (research R4).
            try:
                mtime = path.stat().st_mtime
                if mtime <= since_ts:
                    continue
                data = path.read_bytes()
            except OSError as exc:
                self._skip(rel, "unreadable", f": {exc.strerror or exc}")
                continue
            latest = max(latest, mtime)
            # Binary content (spec 002, research R1): a NUL byte anywhere. This also
            # guarantees no NUL reaches the store, which Postgres rejects.
            if b"\x00" in data:
                self._skip(rel, "binary")
                continue
            yield Document(
                id=f"{self.name}:{rel}",
                source=self.source_type,
                source_name=self.name,
                title=rel,
                content=data.decode("utf-8", errors="replace"),
                url=path.as_uri(),
                mime_type=mimetypes.guess_type(path.name)[0] or "text/plain",
                metadata={"path": rel},
                acl=self.acl.model_copy(deep=True),
                updated_at=datetime.fromtimestamp(mtime, UTC),
            )
        self._cursor = f"{latest}{_ACCESS_TAG}{self.access.fingerprint()}"

    def cursor(self) -> str | None:
        return self._cursor

    def skipped(self) -> list[SkippedFile]:
        return list(self._skipped)
