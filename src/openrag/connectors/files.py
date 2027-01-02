"""Indexes text files from a local directory."""

from __future__ import annotations

import base64
import fnmatch
import json
import logging
import mimetypes
import os
import time
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from openrag.connectors.errors import SourceUnavailable
from openrag.connectors.registry import register
from openrag.core.config import SourceConfig
from openrag.core.models import Document, ListedItem, SkippedFile, SourceListing, SourceType
from openrag.parsers.pdf import PdfParserUnavailable

log = logging.getLogger(__name__)

DEFAULT_INCLUDE = ["**/*.md", "**/*.txt", "**/*.rst"]
_ACCESS_TAG = "|access="
_RETRY_TAG = "|retry="
_MAX_RETRY = 1000  # paths remembered for retry in the cursor
_CHUNK = 1 << 20  # read files in 1 MB chunks so a large binary is dropped early


def _could_contain(folder: tuple[str, ...], pattern: str) -> bool:
    """Whether a file inside ``folder`` (path parts relative to the root) could match
    the glob ``pattern``. Used to report only locked folders the source covers.

    Matching ignores case, so a doubtful folder is reported rather than hidden.
    """

    def match(d: tuple[str, ...], p: tuple[str, ...]) -> bool:
        if not d:
            return bool(p)  # something is left to match inside the folder
        if not p:
            return False
        if p[0] == "**":
            return match(d, p[1:]) or match(d[1:], p)
        return fnmatch.fnmatch(d[0].lower(), p[0].lower()) and match(d[1:], p[1:])

    return match(folder, tuple(x for x in pattern.split("/") if x not in ("", ".")))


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

    def _rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _covers(self, folder: Path) -> bool:
        """Whether the source could include files inside ``folder``."""
        parts = folder.relative_to(self.root).parts
        return any(_could_contain(parts, pattern) for pattern in self.include)

    def _paths(self) -> list[Path]:
        """Matching files. Paths or folders that can't be read are reported as
        ``unreadable`` instead of failing the sync (spec 002 FR-003/FR-004)."""
        # Find locked folders first, by their permissions rather than by an error from
        # is_file(): Python 3.14 returns False there instead of raising (review of #29).
        locked: set[Path] = set()

        def lock(path: Path, why: str) -> None:
            if path != self.root and path not in locked:
                locked.add(path)
                self._skip(self._rel(path) + "/", "unreadable", f": {why}")

        def report(err: OSError) -> None:  # folders that can't be listed at all
            if err.filename:
                lock(Path(err.filename), err.strerror or str(err))

        for dirpath, dirnames, _ in os.walk(self.root, onerror=report):
            for name in list(dirnames):
                sub = Path(dirpath) / name
                if not self._covers(sub):  # outside the source: not walked, not reported
                    dirnames.remove(name)
                elif not os.access(sub, os.R_OK | os.X_OK):  # e.g. 0o444: not enterable
                    lock(sub, "permission denied")
                    dirnames.remove(name)

        seen: set[Path] = set()
        try:
            for pattern in self.include:
                for p in self.root.glob(pattern):
                    if any(parent in locked for parent in p.parents):
                        continue  # already reported as a locked folder
                    try:
                        if p.is_file():
                            seen.add(p)
                    except OSError as exc:
                        self._skip(self._rel(p), "unreadable", f": {exc.strerror or exc}")
        except PermissionError:  # the root itself (spec 004)
            raise SourceUnavailable(self.name, self.root, "cannot be read") from None
        return sorted(seen)

    def _retry_paths(self, since: str | None) -> set[str]:
        """Paths the previous sync couldn't read; checked again whatever their mtime."""
        if not since or _RETRY_TAG not in since or self._since_timestamp(since) == 0.0:
            return set()
        try:
            raw = base64.urlsafe_b64decode(since.rsplit(_RETRY_TAG, 1)[1].encode())
            return set(json.loads(raw))
        except (ValueError, TypeError):
            return set()

    def _since_timestamp(self, since: str | None) -> float:
        """Timestamp to sync from, or 0.0 (everything) if access changed since `since`.

        Cursors look like ``<mtime>|access=<fingerprint>``. A different fingerprint, or a
        cursor from before access settings existed (no fingerprint), means documents
        already indexed may carry other access rules, so every file is emitted again
        (spec 001 FR-007; data-model.md Sync cursor).
        """
        if not since:
            return 0.0
        mtime, tag, rest = since.partition(_ACCESS_TAG)
        fingerprint = rest.split(_RETRY_TAG, 1)[0]
        if not tag or fingerprint != self.access.fingerprint():
            return 0.0
        return float(mtime)

    def _skip(self, rel: str, reason: Literal["binary", "unreadable"], detail: str = "") -> None:
        # A name that isn't valid UTF-8 can't be written as JSON: show it with U+FFFD.
        rel = rel.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
        self._skipped.append(SkippedFile(path=rel, reason=reason))
        log.warning("source %s: skipped %s (%s)%s", self.name, rel, reason, detail)

    def _read_text_bytes(self, path: Path) -> bytes | None:
        """The file's bytes, or None if it is binary (a NUL byte anywhere; spec 002 R1).
        Read in chunks so a large binary is dropped at its first NUL."""
        parts: list[bytes] = []
        with path.open("rb") as f:
            while chunk := f.read(_CHUNK):
                if b"\x00" in chunk:
                    return None
                parts.append(chunk)
        return b"".join(parts)

    @staticmethod
    def _is_pdf(path: Path) -> bool:
        return path.suffix.lower() == ".pdf"

    @staticmethod
    def _pdf_available() -> bool:
        """Whether the optional pdf extra is installed, without importing its parser."""
        import importlib.util

        return importlib.util.find_spec("pypdf") is not None

    def _read_content(self, path: Path) -> str | None:
        """The document's text, or None when it is binary / has no text.

        PDFs go through the optional pdf extra (spec 011, #9). A missing extra
        propagates as PdfParserUnavailable so the sync fails with the install hint
        instead of silently skipping every PDF (FR-005).
        """
        if self._is_pdf(path):
            from openrag.parsers.pdf import PdfParserUnavailable, extract_text

            try:
                text = extract_text(path)
            except PdfParserUnavailable:
                raise
            except OSError:  # unreadable right now, not corrupt: let the caller report it
                raise
            except Exception:  # corrupt or encrypted PDF: skip it, keep syncing
                return None
            return text if text.strip() else None
        data = self._read_text_bytes(path)
        return None if data is None else data.decode("utf-8", errors="replace")

    def access_changed(self, since: str | None) -> bool:
        """True when `since` is missing, from before access settings, or has another
        fingerprint: the indexed copies may carry other ACLs (spec 001 FR-007)."""
        return self._since_timestamp(since) == 0.0

    async def list_items(self) -> SourceListing:
        """Every included file and whether it can be indexed (ADR 0015).

        Reads no content: a file is classified by its name and a cheap seek. A locked
        folder is reported in ``unlistable`` instead of being reported as absent, so a
        permission problem never looks like a deletion. A listing failure (the root is
        gone, or unreadable) raises ``SourceUnavailable`` before anything is written.
        """
        self._check_root()  # before anything else: a vanished root must not look empty
        saved, self._skipped = self._skipped, []
        items: list[ListedItem] = []
        try:
            paths = self._paths()
            for path in paths:
                rel = self._rel(path)
                try:
                    rel.encode("utf-8")
                except UnicodeEncodeError:  # can't be stored or shown, like fetch()
                    self._skip(rel, "unreadable", ": file name is not valid UTF-8")
                    continue
                if self._is_pdf(path):
                    # A PDF is either parsed (present) or cannot be indexed at all.
                    # Whether it has text is only known once parsed: read() decides and
                    # the pipeline keeps the earlier copy if it cannot be read now.
                    if not self._pdf_available():
                        raise PdfParserUnavailable(
                            "PDF parsing needs the pdf extra: pip install 'openrag[pdf]'"
                        )
                    items.append(ListedItem(path=rel, status="present"))
                    continue
                try:
                    with path.open("rb") as f:
                        is_binary = b"\x00" in f.read(_CHUNK)
                except OSError as exc:
                    self._skip(rel, "unreadable", f": {exc.strerror or exc}")
                    items.append(ListedItem(path=rel, status="unreadable"))
                    continue
                items.append(ListedItem(path=rel, status="binary" if is_binary else "present"))
            unlistable = [s.path for s in self._skipped if s.path.endswith("/")]
        finally:
            self._skipped = saved
        return SourceListing(items=items, unlistable=unlistable)

    async def read(self, paths: Sequence[str]) -> AsyncIterator[Document]:
        """Documents for the given relative paths, through the same reader as fetch().

        Used by the pipeline for items it decided to index (a new file, a changed one, or
        one whose access was re-applied). A path that vanished or turned binary since the
        listing is skipped and yields nothing: the pipeline keeps the earlier decision.
        """
        wanted = set(paths)
        for path in self._paths():
            rel = self._rel(path)
            if rel not in wanted:
                continue
            try:
                mtime = path.stat().st_mtime
                content = self._read_content(path)
            except OSError as exc:
                self._skip(rel, "unreadable", f": {exc.strerror or exc}")
                continue
            if content is None:
                self._skip(rel, "binary" if not self._is_pdf(path) else "unreadable")
                continue
            yield self._document(path, mtime, content)

    def _document(self, path: Path, mtime: float, content: str) -> Document:
        rel = self._rel(path)
        return Document(
            id=f"{self.name}:{rel}",
            source=self.source_type,
            source_name=self.name,
            title=rel,
            content=content,
            url=path.as_uri(),
            mime_type=mimetypes.guess_type(path.name)[0] or "text/plain",
            metadata={"path": rel},
            acl=self.acl.model_copy(deep=True),
            updated_at=datetime.fromtimestamp(mtime, UTC),
        )

    async def fetch(self, since: str | None = None) -> AsyncIterator[Document]:
        self._check_root()  # before yielding anything: a failed sync writes nothing
        since_ts = self._since_timestamp(since)
        retry = self._retry_paths(since)
        retry_dirs = tuple(p for p in retry if p.endswith("/"))
        latest = since_ts
        # A file dated in the future must not push the cursor past now: later edits to
        # other files would then look old and be missed (review of #36, item 5). Such a
        # file is simply read again on each sync until its date has passed.
        started = time.time()
        self._skipped = []
        for path in self._paths():
            rel = self._rel(path)
            try:
                rel.encode("utf-8")
            except UnicodeEncodeError:  # name isn't valid UTF-8: can't be stored or shown
                self._skip(rel, "unreadable", ": file name is not valid UTF-8")
                continue
            # One bad file never fails the sync (spec 002 FR-003/FR-004, research R3).
            try:
                mtime = path.stat().st_mtime
                if mtime <= since_ts and rel not in retry and not rel.startswith(retry_dirs):
                    continue
                content = self._read_content(path)
            except OSError as exc:
                self._skip(rel, "unreadable", f": {exc.strerror or exc}")
                continue
            latest = max(latest, min(mtime, started))
            if content is None:  # binary, or a PDF with no text
                self._skip(rel, "binary" if not self._is_pdf(path) else "unreadable")
                continue
            yield self._document(path, mtime, content)
        cursor = f"{latest}{_ACCESS_TAG}{self.access.fingerprint()}"
        # Unreadable paths are remembered in the cursor and checked again next time,
        # whatever their mtime: fixing permissions doesn't change it (spec 002 R4).
        unreadable = sorted({s.path for s in self._skipped if s.reason == "unreadable"})
        if unreadable:
            if len(unreadable) > _MAX_RETRY:
                log.warning(
                    "source %s: %d unreadable paths; only the first %d are retried",
                    self.name,
                    len(unreadable),
                    _MAX_RETRY,
                )
            encoded = base64.urlsafe_b64encode(json.dumps(unreadable[:_MAX_RETRY]).encode())
            cursor += _RETRY_TAG + encoded.decode()
        self._cursor = cursor

    def cursor(self) -> str | None:
        return self._cursor

    def skipped(self) -> list[SkippedFile]:
        return list(self._skipped)
