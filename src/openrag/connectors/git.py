"""Indexes a local Git working tree (tracked files only).

TODO: commits, blame, and PR/review comments via the GitHub/GitLab APIs.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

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

    def _paths(self) -> list[Path]:
        out = subprocess.run(
            ["git", "-C", str(self.root), "ls-files", "-z"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        tracked = {self.root / p for p in out.split("\0") if p}
        return [p for p in super()._paths() if p in tracked]
