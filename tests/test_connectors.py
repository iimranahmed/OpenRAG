from pathlib import Path

from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.core.config import SourceConfig
from openrag.core.models import SourceType
from openrag.indexing import InMemoryKeywordStore
from openrag.worker.pipeline import ingest


async def test_files_connector_and_incremental_sync(docs_dir: Path) -> None:
    conn = build_connector(
        SourceConfig(type=SourceType.FILES, name="docs", options={"path": str(docs_dir)})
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
        SourceConfig(type=SourceType.FILES, name="docs", options={"path": str(docs_dir)})
    )
    store = InMemoryKeywordStore()
    await ingest(conn, TextChunker(), [store])
    await ingest(conn, TextChunker(), [store])
    assert len(store) == 3
