"""ChunkStore.delete_matching (ADR 0013): a connector withdraws documents it can no longer
name one by one. Shared by every store; test_pgvector runs the same check on Postgres."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from openrag.core.interfaces import ChunkStore
from openrag.core.models import ACL, Chunk, Document, DocumentSelector, SourceType
from openrag.embeddings import HashEmbedder
from openrag.indexing.memory import InMemoryKeywordStore
from openrag.indexing.vector_memory import InMemoryVectorStore
from openrag.worker.pipeline import ingest


def _chunk(doc: str, source: str, **meta: Any) -> Chunk:
    return Chunk(
        id=f"{doc}/0",
        document_id=doc,
        content=f"text of {doc}",
        position=0,
        acl=ACL(public=True),
        metadata={"source_name": source, **meta},
    )


CHUNKS = [
    _chunk("jira:1", "jira", project="PAY"),
    _chunk("jira:1#comment-5", "jira", project="PAY"),
    _chunk("jira:1#comment-6", "jira", project="PAY"),
    _chunk("jira:10#comment-7", "jira", project="PAY"),  # same digits, other issue
    _chunk("jira:2", "jira", project="HR"),
    _chunk("jira:2#comment-8", "jira", project="HR"),
    _chunk("jira2:1#comment-5", "jira2", project="PAY"),  # another source
    _chunk("docs:jira:1#comment-9", "docs"),
]


async def check_delete_matching(store: ChunkStore, left: Callable[[], Awaitable[set[str]]]) -> None:
    """``left()`` gives the ids of the documents the store still holds."""
    await store.upsert(CHUNKS)
    everything = {c.document_id for c in CHUNKS}

    await store.delete_matching(DocumentSelector(source_name="jira", id_prefix="jira:1#comment-"))
    assert await left() == everything - {"jira:1#comment-5", "jira:1#comment-6"}

    await store.delete_matching(
        DocumentSelector(source_name="jira", id_prefix="jira:", metadata={"project": "HR"})
    )
    assert await left() == everything - {
        "jira:1#comment-5",
        "jira:1#comment-6",
        "jira:2",
        "jira:2#comment-8",
    }

    await store.delete_matching(DocumentSelector(source_name="nobody", id_prefix=""))
    await store.delete_matching(DocumentSelector(source_name="jira", metadata={"project": "X"}))
    assert len(await left()) == 4  # nothing of another source, nothing unmatched


@pytest.mark.parametrize("kind", ["keyword", "vector"])
async def test_memory_stores_delete_matching(kind: str) -> None:
    store: InMemoryKeywordStore | InMemoryVectorStore = (
        InMemoryKeywordStore() if kind == "keyword" else InMemoryVectorStore(HashEmbedder())
    )

    async def left() -> set[str]:
        return {c.document_id for c in store._chunks.values()}  # noqa: SLF001

    await check_delete_matching(store, left)


class _Replacing:
    name = "jira"

    def __init__(self, source_name: str) -> None:
        self.source_name = source_name

    async def fetch(self, since: str | None = None):  # type: ignore[no-untyped-def]
        yield Document(
            id="jira:1",
            source=SourceType.JIRA,
            source_name="jira",
            title="t",
            content="",
            replaces=DocumentSelector(source_name=self.source_name, id_prefix="jira:1#"),
        )

    def cursor(self) -> str | None:
        return None

    def skipped(self) -> list[Any]:
        return []


async def test_ingest_applies_a_documents_replacement_first() -> None:
    from openrag.chunking.text import TextChunker

    store = InMemoryKeywordStore()
    await store.upsert(CHUNKS)
    await ingest(_Replacing("jira"), TextChunker(), [store])
    assert {c.document_id for c in store._chunks.values()} == {  # noqa: SLF001
        c.document_id for c in CHUNKS
    } - {"jira:1", "jira:1#comment-5", "jira:1#comment-6"}


async def test_a_connector_cannot_replace_another_sources_documents() -> None:
    from openrag.chunking.text import TextChunker

    store = InMemoryKeywordStore()
    await store.upsert(CHUNKS)
    with pytest.raises(ValueError, match="replace documents of source jira2"):
        await ingest(_Replacing("jira2"), TextChunker(), [store])
    assert len(store._chunks) == len(CHUNKS)  # noqa: SLF001


def test_the_selector_is_not_part_of_the_documents_json() -> None:
    doc = Document(
        id="x",
        source=SourceType.JIRA,
        source_name="jira",
        title="t",
        content="c",
        replaces=DocumentSelector(source_name="jira"),
    )
    assert "replaces" not in doc.model_dump()
