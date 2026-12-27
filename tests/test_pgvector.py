"""Integration tests: set OPENRAG_TEST_PG_URL to a Postgres with pgvector available, e.g.

docker run -d --name openrag-pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg16
OPENRAG_TEST_PG_URL=postgresql://postgres:test@localhost:55432/postgres pytest -m integration
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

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
    await s.wait_for_maintenance()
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


async def test_keyword_search_ranks_stems_and_enforces_acl(store) -> None:  # type: ignore[no-untyped-def]
    await store.upsert(
        [
            Chunk(
                id="h",
                document_id="d1",
                position=0,
                acl=ACL(public=True),
                content="Use jitter between attempts.",
                metadata={"breadcrumb": "payments.md › Retry policy"},
            ),
            Chunk(
                id="b",
                document_id="d2",
                position=0,
                acl=ACL(public=True),
                content="Our retry policies cover gateway timeouts.",
            ),
            Chunk(
                id="s",
                document_id="d3",
                position=0,
                acl=ACL(groups={"sre"}),
                content="Retry policy incident: duplicate charges.",
            ),
            Chunk(
                id="x",
                document_id="d4",
                position=0,
                acl=ACL(public=True),
                content="Team lunch menu.",
            ),
        ]
    )
    bob = Principal(user_id="bob")
    hits = await store.search_keyword("Why did we change the retry policy?", bob, 10)
    ids = [h.chunk.id for h in hits]
    assert set(ids) == {"h", "b"}  # stemming: "policies" matches "policy"; ACL hides "s"
    assert ids[0] == "h"  # heading (breadcrumb) matches outrank body matches
    assert all(h.retriever == "pg_fts" for h in hits)

    # Any word may match (OR): "jitter" alone finds h even though "lunch" doesn't appear.
    assert [h.chunk.id for h in await store.search_keyword("jitter lunch", bob, 10)] in (
        ["h", "x"],
        ["x", "h"],
    )
    sre = Principal(user_id="eve", groups={"sre"})
    assert "s" in {h.chunk.id for h in await store.search_keyword("duplicate charges", sre, 10)}


@pytest.mark.parametrize(
    "query", ["", "the and of", "it's", "a:b & c | !d", "'); DROP TABLE x; --", '\\ "" <-> *']
)
async def test_keyword_search_handles_odd_queries(store, query) -> None:  # type: ignore[no-untyped-def]
    await store.upsert([chunk("1", "d1", "plain text", ACL(public=True))])
    assert isinstance(await store.search_keyword(query, Principal(user_id="x"), 5), list)
    assert await store.count() == 1


async def test_keyword_searcher_adapter(store) -> None:  # type: ignore[no-untyped-def]
    await store.upsert([chunk("1", "d1", "exponential backoff", ACL(public=True))])
    [hit] = await store.keyword_searcher().search("backoff", Principal(user_id="x"), 5)
    assert hit.chunk.id == "1"


async def test_existing_table_gets_fulltext_column() -> None:
    """Tables created before full-text search existed are migrated on open()."""
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_legacy_{uuid.uuid4().hex[:8]}"
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await conn.execute(
            sql.SQL(
                "CREATE TABLE {} (id text PRIMARY KEY, document_id text NOT NULL, "
                "position integer NOT NULL, parent_id text, content text NOT NULL, "
                "metadata jsonb NOT NULL DEFAULT '{{}}', entities text[] NOT NULL DEFAULT '{{}}', "
                "acl_public boolean NOT NULL DEFAULT false, "
                "acl_users text[] NOT NULL DEFAULT '{{}}', "
                "acl_groups text[] NOT NULL DEFAULT '{{}}', embedding vector(64) NOT NULL, "
                "updated_at timestamptz NOT NULL DEFAULT now())"
            ).format(sql.Identifier(table))
        )
        await conn.execute(
            sql.SQL(
                "INSERT INTO {} (id, document_id, position, content, acl_public, embedding) "
                "VALUES ('old', 'd', 0, 'legacy backoff row', true, %s)"
            ).format(sql.Identifier(table)),
            ("[" + ",".join(["0.125"] * 64) + "]",),
        )

    async def table_state() -> tuple[int, bool | None]:
        """(physical file id, whether the full-text index exists and is valid)."""
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            row = await (
                await conn.execute(
                    "SELECT pg_relation_filenode(quote_ident(%s)), "
                    "(SELECT indisvalid FROM pg_index "
                    " WHERE indexrelid = to_regclass(quote_ident(%s)))",
                    (table, f"{table}_tsv_idx"),
                )
            ).fetchone()
        assert row is not None
        return row[0], row[1]

    filenode_before, _ = await table_state()
    s = PgVectorStore(
        PG_URL, HashEmbedder(dimensions=64), table=table, max_pool_size=2, backfill_batch_size=1
    )
    try:
        await s.open()
        # open() added the column without rewriting the table (same physical file).
        assert (await table_state())[0] == filenode_before
        # New writes are searchable immediately, before background maintenance runs.
        await s.upsert([chunk("new", "d2", "fresh backoff row", ACL(public=True))])
        await s.wait_for_maintenance()
        hits = await s.search_keyword("backoff", Principal(user_id="x"), 5)
        assert {h.chunk.id for h in hits} == {"old", "new"}  # legacy row backfilled
        assert (await table_state())[1] is True  # index built CONCURRENTLY and valid
        await s.close()

        other = PgVectorStore(
            PG_URL, HashEmbedder(dimensions=64), table=table, text_search_config="simple"
        )
        with pytest.raises(ValueError, match="text search config"):
            await other.open()
    finally:
        await s.close()
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))


@pytest.mark.parametrize("spelling", ["English", "pg_catalog.english"])
async def test_reopen_with_equivalent_config_spelling(spelling: str) -> None:
    """Postgres normalises config names; reopening must not report a false mismatch."""
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_cfg_{uuid.uuid4().hex[:8]}"
    try:
        for _ in range(2):
            s = PgVectorStore(
                PG_URL, HashEmbedder(dimensions=64), table=table, text_search_config=spelling
            )
            await s.open()
            await s.close()
        with pytest.raises(Exception, match="does not exist"):
            await PgVectorStore(
                PG_URL, HashEmbedder(dimensions=64), table=table, text_search_config="klingon"
            ).open()
    finally:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))


async def test_mismatch_checks_work_for_mixed_case_table_names() -> None:
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"Test_Mixed_{uuid.uuid4().hex[:8]}"
    try:
        s = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table)
        await s.open()
        await s.close()
        with pytest.raises(ValueError, match="text search config"):
            await PgVectorStore(
                PG_URL, HashEmbedder(dimensions=64), table=table, text_search_config="simple"
            ).open()
        with pytest.raises(ValueError, match="64-dimension"):
            await PgVectorStore(PG_URL, HashEmbedder(dimensions=32), table=table).open()
    finally:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))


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
        keyword_store=StoreConfig(type="postgres"),
        sources=[SourceConfig(type=SourceType.FILES, name="docs", options={"path": str(docs_dir)})],
    )
    try:
        with TestClient(create_app(cfg)) as client:  # runs lifespan: open()/close()
            assert client.post("/v1/sources/docs/sync").json()["chunks"] == 3
            hits = client.post("/v1/search", json={"query": "exponential backoff"}).json()
            assert "exponential backoff" in hits[0]["chunk"]["content"]
        # A fresh app (as after a restart) finds the same content without re-syncing,
        # through both the vector and the full-text index.
        app = create_app(cfg)
        with TestClient(app) as client:
            hits = client.post("/v1/search", json={"query": "exponential backoff"}).json()
            assert "exponential backoff" in hits[0]["chunk"]["content"]
            assert hits[0]["retriever"] == "rrf"
            [vector, keyword] = app.state.retriever.searchers
            who = Principal(user_id="anonymous")
            assert client.portal.call(keyword.search, "backoff", who, 5)[0].retriever == "pg_fts"
            assert client.portal.call(vector.search, "backoff", who, 5)[0].retriever == "pgvector"
    finally:
        with connect(PG_URL, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))


@asynccontextmanager
async def legacy_table(ids: list[str]) -> AsyncIterator[str]:
    """A chunk table as created before full-text search existed, with one row per id."""
    from psycopg import AsyncConnection, sql

    assert PG_URL
    table = f"test_legacy_{uuid.uuid4().hex[:8]}"
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await conn.execute(
            sql.SQL(
                "CREATE TABLE {} (id text PRIMARY KEY, document_id text NOT NULL, "
                "position integer NOT NULL, parent_id text, content text NOT NULL, "
                "metadata jsonb NOT NULL DEFAULT '{{}}', entities text[] NOT NULL DEFAULT '{{}}', "
                "acl_public boolean NOT NULL DEFAULT false, "
                "acl_users text[] NOT NULL DEFAULT '{{}}', "
                "acl_groups text[] NOT NULL DEFAULT '{{}}', embedding vector(64) NOT NULL, "
                "updated_at timestamptz NOT NULL DEFAULT now())"
            ).format(sql.Identifier(table))
        )
        for i in ids:
            await conn.execute(
                sql.SQL(
                    "INSERT INTO {} (id, document_id, position, content, acl_public, embedding) "
                    "VALUES (%s, %s, 0, 'legacy backoff row', true, %s)"
                ).format(sql.Identifier(table)),
                (i, f"doc-{i}", "[" + ",".join(["0.125"] * 64) + "]"),
            )
    try:
        yield table
    finally:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))


async def count_missing_tsv(table: str) -> int:
    from psycopg import AsyncConnection, sql

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        row = await (
            await conn.execute(
                sql.SQL("SELECT count(*) FROM {} WHERE tsv IS NULL").format(sql.Identifier(table))
            )
        ).fetchone()
    assert row is not None
    return int(row[0])


async def test_open_on_up_to_date_table_takes_no_table_lock(store) -> None:  # type: ignore[no-untyped-def]
    """Restarts and extra replicas must start even while the table is busy."""
    import time

    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL) as blocker:
        await blocker.execute(
            sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(sql.Identifier(store.table))
        )
        other = PgVectorStore(
            PG_URL, HashEmbedder(dimensions=64), table=store.table, lock_timeout="500ms"
        )
        started = time.monotonic()
        await other._ensure_schema()  # schema step only; maintenance would wait on rows
        assert time.monotonic() - started < 2
        await blocker.rollback()


async def test_upgrade_fails_fast_instead_of_queueing_behind_a_lock() -> None:
    import time

    from psycopg import AsyncConnection, errors, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    async with legacy_table(["a"]) as table, await AsyncConnection.connect(PG_URL) as blocker:
        await blocker.execute(
            sql.SQL("LOCK TABLE {} IN ACCESS SHARE MODE").format(sql.Identifier(table))
        )
        s = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table, lock_timeout="500ms")
        started = time.monotonic()
        with pytest.raises(errors.LockNotAvailable):
            await s.open()
        assert time.monotonic() - started < 5
        await blocker.rollback()


async def test_maintenance_waits_for_another_instance_then_finishes() -> None:
    """If the instance doing maintenance goes away, the others finish it without a
    restart."""
    from psycopg import AsyncConnection

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    async with legacy_table(["a", "b"]) as table:
        s = PgVectorStore(
            PG_URL,
            HashEmbedder(dimensions=64),
            table=table,
            max_pool_size=2,
            maintenance_retry_seconds=0.1,
        )
        try:
            async with await AsyncConnection.connect(PG_URL, autocommit=True) as other_instance:
                await other_instance.execute(
                    "SELECT pg_advisory_lock(hashtext(%s))", (f"openrag:maintenance:{table}",)
                )
                await s.open()
                await asyncio.sleep(0.5)
                assert s._maintenance is not None and not s._maintenance.done()
                assert await count_missing_tsv(table) == 2  # left to the other instance
            # The other instance disconnected (lock released) without finishing.
            await asyncio.wait_for(s.wait_for_maintenance(), timeout=10)
            assert await count_missing_tsv(table) == 0
        finally:
            await s.close()


async def test_writes_from_older_code_keep_tsv_in_step(store) -> None:  # type: ignore[no-untyped-def]
    """An instance on the previous version writes rows without touching tsv; the
    trigger must still index the new text (rolling upgrades)."""
    from psycopg import AsyncConnection, sql

    assert PG_URL
    await store.upsert([chunk("1", "d1", "retry policy", ACL(public=True))])
    t = sql.Identifier(store.table)
    vec = "[" + ",".join(["0.125"] * 64) + "]"
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as old_code:
        # The previous version's upsert: no tsv column in the statement.
        await old_code.execute(
            sql.SQL(
                "INSERT INTO {} (id, document_id, position, content, acl_public, embedding) "
                "VALUES ('1', 'd1', 0, 'circuit breaker', true, %s) "
                "ON CONFLICT (id) DO UPDATE SET content = EXCLUDED.content"
            ).format(t),
            (vec,),
        )
        await old_code.execute(
            sql.SQL(
                "INSERT INTO {} (id, document_id, position, content, acl_public, embedding) "
                "VALUES ('2', 'd2', 0, 'bulkhead isolation', true, %s)"
            ).format(t),
            (vec,),
        )
    who = Principal(user_id="x")
    assert [h.chunk.id for h in await store.search_keyword("circuit breaker", who, 5)] == ["1"]
    assert await store.search_keyword("retry policy", who, 5) == []
    assert [h.chunk.id for h in await store.search_keyword("bulkhead", who, 5)] == ["2"]


async def test_backfill_retries_rows_that_were_locked() -> None:
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    async with legacy_table(["a", "b", "c", "d"]) as table:
        s = PgVectorStore(
            PG_URL,
            HashEmbedder(dimensions=64),
            table=table,
            max_pool_size=2,
            backfill_batch_size=1,
            maintenance_retry_seconds=0.1,
        )
        key = f"openrag:maintenance:{table}"
        try:
            holder = await AsyncConnection.connect(PG_URL, autocommit=True)
            # Hold off maintenance while the schema is upgraded...
            await holder.execute("SELECT pg_advisory_lock(hashtext(%s))", (key,))
            await s.open()
            async with await AsyncConnection.connect(PG_URL) as blocker:
                # ...lock row "b" in another transaction, then let maintenance run.
                await blocker.execute(
                    sql.SQL("SELECT 1 FROM {} WHERE id = 'b' FOR UPDATE").format(
                        sql.Identifier(table)
                    )
                )
                await holder.close()
                await asyncio.sleep(0.8)
                assert s._maintenance is not None and not s._maintenance.done()
                assert await count_missing_tsv(table) == 1  # only the locked row is left
                await blocker.rollback()
                await asyncio.wait_for(s.wait_for_maintenance(), timeout=10)
            assert await count_missing_tsv(table) == 0
        finally:
            await s.close()


@pytest.mark.parametrize("lexeme", ["a\\b", "it's", "x''y", "\\", "plain"])
async def test_tsquery_lexeme_quoting_round_trips(lexeme: str) -> None:
    """Lexemes with backslashes or quotes must reach tsquery unchanged."""
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import _TSQUERY_LEXEME

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        row = await (
            await conn.execute(
                sql.SQL(
                    "SELECT array_to_tsvector(ARRAY[%(l)s]) @@ (" + _TSQUERY_LEXEME + ")::tsquery "
                    "FROM (SELECT %(l)s::text AS lexeme) x"
                ),
                {"l": lexeme},
            )
        ).fetchone()
    assert row == (True,)
