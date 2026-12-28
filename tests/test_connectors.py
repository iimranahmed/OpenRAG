import subprocess
from pathlib import Path

import pytest

from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.core.config import AccessConfig, SourceConfig
from openrag.core.models import ACL, SourceType
from openrag.indexing import InMemoryKeywordStore
from openrag.worker.pipeline import ingest


async def test_files_connector_and_incremental_sync(docs_dir: Path) -> None:
    conn = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(docs_dir)},
            access=AccessConfig(public=True),
        )
    )
    store = InMemoryKeywordStore()

    first = await ingest(conn, TextChunker(), [store])
    assert first.documents == 2  # .bin is excluded by default include patterns
    assert first.chunks == 3

    second = await ingest(conn, TextChunker(), [store], since=first.cursor)
    assert second.documents == 0
    assert len(store) == 3


async def test_reingest_replaces_old_chunks(docs_dir: Path) -> None:
    conn = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(docs_dir)},
            access=AccessConfig(public=True),
        )
    )
    store = InMemoryKeywordStore()
    await ingest(conn, TextChunker(), [store])
    await ingest(conn, TextChunker(), [store])
    assert len(store) == 3


ACCESS_CASES = [
    ({"users": ["alice"]}, ACL(users={"alice"})),
    ({"groups": ["payments"]}, ACL(groups={"payments"})),
    ({"users": ["alice"], "groups": ["payments"]}, ACL(users={"alice"}, groups={"payments"})),
    ({"public": True}, ACL(public=True)),
]


@pytest.mark.parametrize(("access", "expected"), ACCESS_CASES)
async def test_files_connector_stamps_configured_access(
    docs_dir: Path, access: dict[str, object], expected: ACL
) -> None:
    conn = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(docs_dir)},
            access=AccessConfig(**access),  # type: ignore[arg-type]
        )
    )
    docs = [d async for d in conn.fetch()]
    assert docs and all(d.acl == expected for d in docs)


@pytest.mark.parametrize(("access", "expected"), ACCESS_CASES)
async def test_git_connector_stamps_configured_access(
    docs_dir: Path, access: dict[str, object], expected: ACL
) -> None:
    subprocess.run(["git", "init", "-q", str(docs_dir)], check=True)
    subprocess.run(["git", "-C", str(docs_dir), "add", "payments.md"], check=True)
    conn = build_connector(
        SourceConfig(
            type=SourceType.GIT,
            name="repo",
            options={"path": str(docs_dir)},
            access=AccessConfig(**access),  # type: ignore[arg-type]
        )
    )
    docs = [d async for d in conn.fetch()]
    assert [d.title for d in docs] == ["payments.md"]  # tracked files only
    assert all(d.acl == expected for d in docs)


# --- US3: the sync cursor carries an access fingerprint (FR-007, data-model.md Sync cursor)


def files_conn(path: Path, **access: object):  # type: ignore[no-untyped-def]
    return build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(path)},
            access=AccessConfig(**access),  # type: ignore[arg-type]
        )
    )


async def test_cursor_carries_the_access_fingerprint(docs_dir: Path) -> None:
    access = AccessConfig(groups={"payments"})
    conn = files_conn(docs_dir, groups=["payments"])
    result = await ingest(conn, TextChunker(), [InMemoryKeywordStore()])
    assert result.cursor is not None
    assert result.cursor.endswith(f"|access={access.fingerprint()}")


async def test_same_access_syncs_incrementally(docs_dir: Path) -> None:
    first = await ingest(files_conn(docs_dir, public=True), TextChunker(), [InMemoryKeywordStore()])
    again = files_conn(docs_dir, public=True)
    assert [d async for d in again.fetch(since=first.cursor)] == []


async def test_changed_access_re_emits_every_file_with_the_new_acl(docs_dir: Path) -> None:
    first = await ingest(files_conn(docs_dir, public=True), TextChunker(), [InMemoryKeywordStore()])
    changed = files_conn(docs_dir, groups=["payments"])  # no file touched
    docs = [d async for d in changed.fetch(since=first.cursor)]
    assert len(docs) == first.documents == 2
    assert all(d.acl == ACL(groups={"payments"}) for d in docs)
    assert changed.cursor() != first.cursor


@pytest.mark.parametrize("old_cursor", ["9999999999.0", "1798368988.6517031"])
async def test_cursor_without_fingerprint_re_emits_every_file(
    docs_dir: Path, old_cursor: str
) -> None:
    """Cursors from before spec 001 hold only a timestamp: treat them as a full sync."""
    docs = [d async for d in files_conn(docs_dir, public=True).fetch(since=old_cursor)]
    assert len(docs) == 2


async def test_no_cursor_emits_every_file(docs_dir: Path) -> None:
    assert len([d async for d in files_conn(docs_dir, public=True).fetch(since=None)]) == 2
