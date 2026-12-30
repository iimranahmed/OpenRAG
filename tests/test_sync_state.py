"""Sync state stores (spec 006): the same behaviour in memory and in Postgres.

The Postgres cases are integration tests: set OPENRAG_TEST_PG_URL (see test_pgvector.py).
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest

from openrag.core.config import OpenRAGConfig, StoreConfig
from openrag.core.interfaces import SyncInProgress, SyncState, SyncStateStore
from openrag.embeddings import HashEmbedder
from openrag.indexing.factory import build_index
from openrag.indexing.sync_state import InMemorySyncState

PG_URL = os.environ.get("OPENRAG_TEST_PG_URL")
needs_pg = [
    pytest.mark.integration,
    pytest.mark.skipif(not PG_URL, reason="OPENRAG_TEST_PG_URL not set"),
]


async def drop_tables(table: str) -> None:
    from psycopg import AsyncConnection, sql

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        for t in (table, f"{table}_sync_state"):
            await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(t)))


@pytest.fixture(params=["memory", pytest.param("postgres", marks=needs_pg)])
async def states(request: pytest.FixtureRequest) -> AsyncIterator[SyncStateStore]:
    if request.param == "memory":
        yield InMemorySyncState()
        return
    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_state_{uuid.uuid4().hex[:8]}"
    store = PgVectorStore(PG_URL, HashEmbedder(dimensions=16), table=table, max_pool_size=3)
    await store.open()
    try:
        yield store.sync_state()
    finally:
        await store.close()
        await drop_tables(table)


async def test_unknown_source_has_no_state(states: SyncStateStore) -> None:
    assert await states.get("docs") is None
    assert await states.all() == {}


async def test_save_then_get(states: SyncStateStore) -> None:
    saved = await states.save(
        SyncState(source="docs", cursor="17|access=ab", documents=3, chunks=9, skipped=1)
    )
    got = await states.get("docs")
    assert got is not None and got == saved
    assert (got.cursor, got.documents, got.chunks, got.skipped) == ("17|access=ab", 3, 9, 1)
    assert got.synced_at is not None and got.synced_at.tzinfo is not None


async def test_save_replaces_and_all_lists_every_source(states: SyncStateStore) -> None:
    await states.save(SyncState(source="docs", cursor="1", documents=5))
    await states.save(SyncState(source="docs", cursor="2", documents=1))
    await states.save(SyncState(source="repo", cursor=None))
    every = await states.all()
    assert set(every) == {"docs", "repo"}
    assert (every["docs"].cursor, every["docs"].documents) == ("2", 1)
    assert every["repo"].cursor is None


async def test_one_lock_per_source(states: SyncStateStore) -> None:
    async with states.lock("docs"):
        with pytest.raises(SyncInProgress):
            async with states.lock("docs"):
                pass
        async with states.lock("repo"):  # other sources aren't blocked
            pass
    async with states.lock("docs"):  # released after the block
        pass


async def test_lock_released_when_the_sync_fails(states: SyncStateStore) -> None:
    with pytest.raises(RuntimeError):
        async with states.lock("docs"):
            raise RuntimeError("sync failed")
    async with states.lock("docs"):
        pass


async def test_concurrent_lock_attempts_admit_exactly_one(states: SyncStateStore) -> None:
    admitted = 0

    async def attempt() -> None:
        nonlocal admitted
        try:
            async with states.lock("docs"):
                admitted += 1
                await asyncio.sleep(0.2)
        except SyncInProgress:
            pass

    await asyncio.gather(*(attempt() for _ in range(5)))
    assert admitted == 1


def test_state_is_durable_only_when_every_writer_is() -> None:
    """Research R3: an in-memory part of the index means state must not outlive a restart."""
    mem = OpenRAGConfig()
    assert isinstance(build_index(mem).sync_state, InMemorySyncState)
    mixed = OpenRAGConfig(
        vector_store=StoreConfig(type="pgvector", url="postgresql://x/y"),
        keyword_store=StoreConfig(type="memory"),
    )
    assert isinstance(build_index(mixed).sync_state, InMemorySyncState)
    for ks in (StoreConfig(type="postgres"), StoreConfig(type="memory", enabled=False)):
        durable = OpenRAGConfig(
            vector_store=StoreConfig(type="pgvector", url="postgresql://x/y"),
            keyword_store=ks,
        )
        assert type(build_index(durable).sync_state).__name__ == "PgSyncState"
