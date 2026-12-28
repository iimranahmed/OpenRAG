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
