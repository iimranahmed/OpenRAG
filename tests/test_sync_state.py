"""Sync state stores (spec 006): the same behaviour in memory and in Postgres.

The Postgres cases are integration tests: set OPENRAG_TEST_PG_URL (see test_pgvector.py).
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest

from openrag.core.config import OpenRAGConfig, StoreConfig
from openrag.core.interfaces import SyncInProgress, SyncInterrupted, SyncState, SyncStateStore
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
    async with states.lock("docs") as lease:
        saved = await lease.save(
            SyncState(
                source="docs",
                cursor="17|access=ab",
                documents=3,
                chunks=9,
                skipped=1,
                settings="f00d",
            )
        )
    got = await states.get("docs")
    assert got is not None and got == saved
    assert (got.cursor, got.documents, got.chunks, got.skipped) == ("17|access=ab", 3, 9, 1)
    assert got.settings == "f00d"
    assert got.synced_at is not None and got.synced_at.tzinfo is not None


async def test_save_replaces_and_all_lists_every_source(states: SyncStateStore) -> None:
    async with states.lock("docs") as lease:
        await lease.save(SyncState(source="docs", cursor="1", documents=5))
        await lease.save(SyncState(source="docs", cursor="2", documents=1))
    async with states.lock("repo") as lease:
        await lease.save(SyncState(source="repo", cursor=None))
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


# --- Review of #36: Postgres-only failure modes


@pytest.fixture
async def pg_store() -> AsyncIterator[object]:
    from openrag.indexing.pgvector import PgVectorStore

    if not PG_URL:
        pytest.skip("OPENRAG_TEST_PG_URL not set")
    table = f"test_state_{uuid.uuid4().hex[:8]}"
    store = PgVectorStore(PG_URL, HashEmbedder(dimensions=16), table=table, max_pool_size=2)
    await store.open()
    try:
        yield store
    finally:
        await store.close()
        await drop_tables(table)


@pytest.mark.integration
async def test_many_locks_do_not_use_up_the_pool(pg_store: object) -> None:
    """Item 2: more syncs than pool connections must not block reads."""
    from contextlib import AsyncExitStack

    states = pg_store.sync_state()  # type: ignore[attr-defined]
    async with AsyncExitStack() as held:
        for i in range(5):  # pool has 2 connections
            await held.enter_async_context(states.lock(f"s{i}"))
        assert await asyncio.wait_for(states.all(), timeout=5) == {}


@pytest.mark.integration
async def test_lost_lock_stops_the_save(pg_store: object) -> None:
    """Item 3: if the lock's connection dies, the save fails and another sync can run."""
    from psycopg import AsyncConnection

    assert PG_URL
    states = pg_store.sync_state()  # type: ignore[attr-defined]
    async with states.lock("docs") as lease:
        pid = lease._conn.info.backend_pid
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as admin:
            await admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
        async with states.lock("docs") as other:  # the lock really was released
            await other.save(SyncState(source="docs", cursor="new"))
        with pytest.raises(SyncInterrupted, match="sync lock"):
            await lease.save(SyncState(source="docs", cursor="old"))
    got = await states.get("docs")
    assert got is not None and got.cursor == "new"  # the newer position survives


@pytest.mark.integration
async def test_rebuilt_index_during_a_sync_stops_the_save(pg_store: object) -> None:
    """Item 4: a sync must not save its position against a rebuilt (empty) index."""
    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    states = pg_store.sync_state()  # type: ignore[attr-defined]
    table = pg_store.table  # type: ignore[attr-defined]
    async with states.lock("docs") as lease:
        await drop_tables(table)
        second = PgVectorStore(PG_URL, HashEmbedder(dimensions=16), table=table)
        await second.open()  # another instance starts and creates a fresh index
        await second.close()
        with pytest.raises(SyncInterrupted, match="rebuilt"):
            await lease.save(SyncState(source="docs", cursor="stale"))
    assert await states.get("docs") is None


# --- #53: follow-ups from the review of #36


def with_options(url: str, options: str) -> str:
    from urllib.parse import quote

    return f"{url}{'&' if '?' in url else '?'}options={quote(options)}"


@pytest.mark.integration
async def test_idle_session_timeout_does_not_drop_the_lock(pg_store: object) -> None:
    """#53 item 1: the lock's connection sits idle for the whole sync; a server that
    drops idle sessions must not take the lock (and the save) with it.

    The timeout is a session default given at connect time. A SET on the session wins
    over it exactly as over postgresql.conf or ALTER ROLE, without changing the shared
    test server for everyone else.
    """
    assert PG_URL
    pg_store.dsn = with_options(PG_URL, "-c idle_session_timeout=1s")  # type: ignore[attr-defined]
    states = pg_store.sync_state()  # type: ignore[attr-defined]
    async with states.lock("docs") as lease:
        await asyncio.sleep(2.5)  # a sync longer than the timeout
        await lease.save(SyncState(source="docs", cursor="after-a-long-sync"))
        params = lease._conn.info.get_parameters()
        assert params.get("keepalives") == "1"  # a network hop can't drop it silently
    got = await states.get("docs")
    assert got is not None and got.cursor == "after-a-long-sync"


@pytest.mark.integration
async def test_refused_lock_connection_is_reported_and_keeps_state(pg_store: object) -> None:
    """#53 item 2: no connection for the lock (e.g. max_connections reached) means the
    sync doesn't start, the error says what to check, and the stored state stays."""
    from openrag.core.interfaces import SyncLockUnavailable

    states = pg_store.sync_state()  # type: ignore[attr-defined]
    async with states.lock("docs") as lease:
        await lease.save(SyncState(source="docs", cursor="kept"))
    pg_store.dsn = "postgresql://postgres@127.0.0.1:1/postgres?connect_timeout=2"  # type: ignore[attr-defined]
    with pytest.raises(SyncLockUnavailable, match="max_connections") as refused:
        async with states.lock("docs"):
            pytest.fail("the sync must not start without its lock")
    assert "'docs'" in str(refused.value)
    got = await states.get("docs")
    assert got is not None and got.cursor == "kept"
