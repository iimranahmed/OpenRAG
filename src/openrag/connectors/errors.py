"""Errors connectors raise for problems with a source as a whole (spec 004, #28)."""

from __future__ import annotations

from pathlib import Path


class SourceUnavailable(Exception):
    """The source can't be synced at all (missing folder, not a Git repository, ...).

    Raised before any document is yielded, so a failed sync writes nothing. Problems with
    single items inside a source are not this error.
    """

    def __init__(self, source: str, path: Path | str, reason: str) -> None:
        self.source = source
        self.path = Path(path)
        self.reason = reason
        super().__init__(f"Source '{source}': {self.path} {reason}")
