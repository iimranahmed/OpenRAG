"""Integration tests: set OPENRAG_TEST_PG_URL to a Postgres with pgvector available, e.g.

docker run -d --name openrag-pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg16
OPENRAG_TEST_PG_URL=postgresql://postgres:test@localhost:55432/postgres pytest -m integration
"""

import os
import uuid
from collections.abc import AsyncIterator

import pytest

from openrag.core.models import ACL, Chunk, Principal
from openrag.embeddings import HashEmbedder

PG_URL = os.environ.get("OPENRAG_TEST_PG_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not PG_URL, reason="OPENRAG_TEST_PG_URL not set"),
]


@pytest.fixture
async def store() -> AsyncIterator["PgVectorStore"]:  # noqa: F821
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_chunks_{uuid.uuid4().hex[:8]}"
    s = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table, max_pool_size=2)
    await s.open()
    try:
        yield s
    finally:
        await s.close()
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))


def chunk(cid: str, doc: str, text: str, acl: ACL) -> Chunk:
    return Chunk(id=cid, document_id=doc, content=text, position=0, acl=acl, metadata={"k": cid})


async def test_upsert_search_and_acl(store) -> None:  # type: ignore[no-untyped-def]
    await store.upsert(
        [
            chunk("1", "d1", "exponential backoff retry policy", ACL(public=True)),
            chunk("2", "d2", "retry policy incident review", ACL(groups={"sre"})),
            chunk("3", "d3", "retry policy for alice only", ACL(users={"alice"})),
            chunk("4", "d4", "team lunch menu", ACL(public=True)),
        ]
    )
    assert await store.count() == 4

    bob = {r.chunk.id for r in await store.search("retry policy", Principal(user_id="bob"), 10)}
    assert bob == {"1", "4"}

    sre = await store.search("retry policy", Principal(user_id="eve", groups={"sre"}), 10)
    assert {r.chunk.id for r in sre} == {"1", "2", "4"}
    assert sre[-1].chunk.id == "4"  # unrelated text ranks last
    assert sre[0].chunk.metadata["k"] in {"1", "2"}
    assert sre[0].chunk.acl.allows(Principal(user_id="eve", groups={"sre"}))

    alice = {r.chunk.id for r in await store.search("retry", Principal(user_id="alice"), 10)}
    assert "3" in alice and "2" not in alice


async def test_upsert_is_idempotent_and_delete_document(store) -> None:  # type: ignore[no-untyped-def]
    c = chunk("1", "d1", "first version", ACL(public=True))
    await store.upsert([c])
    await store.upsert([c.model_copy(update={"content": "second version"})])
    assert await store.count() == 1
    [hit] = await store.search("second version", Principal(user_id="x"), 5)
    assert hit.chunk.content == "second version"

    await store.delete_document("d1")
    assert await store.count() == 0


async def test_dimension_mismatch_is_reported(store) -> None:  # type: ignore[no-untyped-def]
    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    other = PgVectorStore(PG_URL, HashEmbedder(dimensions=32), table=store.table)
    with pytest.raises(ValueError, match="64-dimension"):
        await other.open()


def test_api_end_to_end_with_pgvector(docs_dir) -> None:  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient
    from psycopg import connect, sql

    from openrag.api.app import create_app
    from openrag.core.config import (
        EmbeddingConfig,
        OpenRAGConfig,
        SourceConfig,
        StoreConfig,
    )
    from openrag.core.models import SourceType

    assert PG_URL
    table = f"test_api_{uuid.uuid4().hex[:8]}"
    cfg = OpenRAGConfig(
        embeddings=EmbeddingConfig(dimensions=64),
        vector_store=StoreConfig(type="pgvector", url=PG_URL, table=table),
        sources=[SourceConfig(type=SourceType.FILES, name="docs", options={"path": str(docs_dir)})],
    )
    try:
        with TestClient(create_app(cfg)) as client:  # runs lifespan: open()/close()
            assert client.post("/v1/sources/docs/sync").json()["chunks"] == 3
            hits = client.post("/v1/search", json={"query": "exponential backoff"}).json()
            assert "exponential backoff" in hits[0]["chunk"]["content"]
    finally:
        with connect(PG_URL, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))
