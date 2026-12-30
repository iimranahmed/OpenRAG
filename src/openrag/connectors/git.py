"""Indexes a local Git working tree (tracked files only).

TODO: commits, blame, and PR/review comments via the GitHub/GitLab APIs.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from openrag.connectors.errors import SourceUnavailable
from openrag.connectors.files import FilesConnector
from openrag.connectors.registry import register
from openrag.core.config import SourceConfig
from openrag.core.models import SourceType


@register(SourceType.GIT)
class GitConnector(FilesConnector):
    source_type = SourceType.GIT

    def __init__(self, config: SourceConfig) -> None:
        config.options.setdefault("include", ["**/*"])
        super().__init__(config)
        self._tracked_dirs: set[Path] = set()

    def _paths(self) -> list[Path]:
        try:
            out = subprocess.run(
                ["git", "-C", str(self.root), "ls-files", "-z"],
                check=True,
                capture_output=True,
            ).stdout
        except FileNotFoundError:
            raise SourceUnavailable(
                self.name, self.root, "can't be synced: Git is required but not installed"
            ) from None
        except subprocess.CalledProcessError as exc:  # spec 004 FR-005
            detail = os.fsdecode(exc.stderr or b"").strip().splitlines()
            raise SourceUnavailable(
                self.name,
                self.root,
                f"is not a Git repository ({detail[0] if detail else f'exit {exc.returncode}'})",
            ) from None
        # Bytes, decoded like file system names, so a name that isn't valid UTF-8 can't
        # fail the whole sync (spec 002 FR-004); fetch() reports it instead.
        tracked = {self.root / os.fsdecode(p) for p in out.split(b"\0") if p}
        # Only folders holding tracked files are walked and reported (review of #29).
        self._tracked_dirs = {d for p in tracked for d in p.parents}
        return [p for p in super()._paths() if p in tracked]

    def _covers(self, folder: Path) -> bool:
        return folder in self._tracked_dirs and super()._covers(folder)
