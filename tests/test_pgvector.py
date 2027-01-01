"""Integration tests: set OPENRAG_TEST_PG_URL to a Postgres with pgvector available, e.g.

docker run -d --name openrag-pg-test -e POSTGRES_PASSWORD=test -p 55432:5432 pgvector/pgvector:pg16
OPENRAG_TEST_PG_URL=postgresql://postgres:test@localhost:55432/postgres pytest -m integration
"""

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
    try:
        yield s
    finally:
        await s.close()
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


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
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


@pytest.mark.parametrize("name", ["x" * 41, "é" * 21, ""])
def test_table_names_too_long_for_derived_names_are_rejected(name: str) -> None:
    from openrag.indexing.pgvector import PgVectorStore

    with pytest.raises(ValueError, match="Invalid table name"):
        PgVectorStore("postgresql://unused", HashEmbedder(dimensions=64), table=name)


@pytest.mark.parametrize("prefix", ["Mixed_Case_", "with-dash-", "with space "])
async def test_quoted_table_names_reopen_cleanly(prefix: str, caplog) -> None:  # type: ignore[no-untyped-def]
    """Names that need quoting work, and the checks on the next start find the
    trigger and indexes (they must not report a false mismatch or missing index)."""
    import logging

    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = prefix + uuid.uuid4().hex[:8]
    caplog.set_level(logging.WARNING, logger="openrag.indexing.pgvector")
    try:
        for _ in range(2):
            s = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table)
            await s.open()
            await s.upsert([chunk("1", "d1", "quoted backoff", ACL(public=True))])
            assert [
                h.chunk.id for h in await s.search_keyword("backoff", Principal(user_id="x"), 5)
            ] == ["1"]
            await s.close()
        assert not [r for r in caplog.records if table in r.getMessage()]
    finally:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


async def test_enabling_keyword_search_later_needs_no_rebuild() -> None:
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_later_{uuid.uuid4().hex[:8]}"
    try:
        s = PgVectorStore(
            PG_URL,
            HashEmbedder(dimensions=64),
            table=table,
            text_search_config="simple",
            keyword_search=False,
        )
        await s.open()
        await s.upsert([chunk("1", "d1", "the policies", ACL(public=True))])
        await s.close()

        s = PgVectorStore(
            PG_URL, HashEmbedder(dimensions=64), table=table, text_search_config="simple"
        )
        await s.open()
        try:
            # "simple" doesn't stem or drop stop words, so "the" matches.
            hits = await s.search_keyword("the", Principal(user_id="x"), 5)
            assert [h.chunk.id for h in hits] == ["1"]
        finally:
            await s.close()
    finally:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


async def test_longest_allowed_table_name_reopens_cleanly(caplog) -> None:  # type: ignore[no-untyped-def]
    """Derived trigger/index names must fit Postgres' 63-byte limit, or the checks on the
    next start would look for names that were truncated at creation."""
    import logging

    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = ("t" + uuid.uuid4().hex)[:40]
    caplog.set_level(logging.WARNING, logger="openrag.indexing.pgvector")
    try:
        for _ in range(2):
            s = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table)
            await s.open()
            await s.close()
        assert not [r for r in caplog.records if table in r.getMessage()]
    finally:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


def test_api_end_to_end_with_pgvector(docs_dir) -> None:  # type: ignore[no-untyped-def]
    from fastapi.testclient import TestClient
    from psycopg import connect, sql

    from openrag.api.app import create_app
    from openrag.core.config import (
        AccessConfig,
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
        sources=[
            SourceConfig(
                type=SourceType.FILES,
                name="docs",
                options={"path": str(docs_dir)},
                access=AccessConfig(public=True),
            )
        ],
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
            conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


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
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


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
        other = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=store.table)
        started = time.monotonic()
        await other._ensure_schema()
        assert time.monotonic() - started < 2
        await blocker.rollback()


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


async def test_table_from_before_fulltext_search_is_reported() -> None:
    from openrag.indexing.pgvector import PgVectorStore, SchemaMismatchError

    assert PG_URL
    async with legacy_table(["a"]) as table:
        with pytest.raises(SchemaMismatchError, match="before full-text search.*DROP TABLE"):
            await PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table).open()

        # Without keyword search the table still works for vector search.
        s = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table, keyword_search=False)
        await s.open()
        try:
            await s.upsert([chunk("b", "d2", "new row", ACL(public=True))])
            assert await s.count() == 2
            assert await s.search("new row", Principal(user_id="x"), 5)
            with pytest.raises(RuntimeError, match="disabled"):
                await s.search_keyword("row", Principal(user_id="x"), 5)
        finally:
            await s.close()


async def test_prerelease_generated_column_is_reported() -> None:
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore, SchemaMismatchError

    assert PG_URL
    async with legacy_table(["a"]) as table:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL(
                    "ALTER TABLE {} ADD COLUMN tsv tsvector GENERATED ALWAYS AS "
                    "(to_tsvector('english'::regconfig, content)) STORED"
                ).format(sql.Identifier(table))
            )
        with pytest.raises(SchemaMismatchError, match="pre-release"):
            await PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table).open()


async def test_missing_index_is_reported_not_rebuilt_at_startup(store, caplog) -> None:  # type: ignore[no-untyped-def]
    import logging

    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    idx = f"{store.table}_embedding_hnsw_idx"
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        await conn.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(idx)))
    caplog.set_level(logging.WARNING, logger="openrag.indexing.pgvector")
    await PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=store.table)._ensure_schema()
    assert any(idx in r.getMessage() and "missing" in r.getMessage() for r in caplog.records)
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        row = await (await conn.execute("SELECT to_regclass(quote_ident(%s))", (idx,))).fetchone()
    assert row == (None,)  # not rebuilt during startup


# --- Spec 007 (#26): the ACL GIN indexes are never used, so they are not created


async def _index_names(table: str) -> set[str]:
    from psycopg import AsyncConnection

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        rows = await (
            await conn.execute("SELECT indexname FROM pg_indexes WHERE tablename = %s", (table,))
        ).fetchall()
    return {r[0] for r in rows}


async def test_new_table_has_no_acl_gin_indexes(store) -> None:  # type: ignore[no-untyped-def]
    """The permission predicate never uses them (#26): a new table must not create them."""
    t = store.table
    assert await _index_names(t) == {
        f"{t}_pkey",
        f"{t}_document_id_idx",
        f"{t}_embedding_hnsw_idx",
        f"{t}_tsv_idx",
    }


async def test_missing_index_warning_never_mentions_the_dropped_acl_indexes(store, caplog) -> None:  # type: ignore[no-untyped-def]
    """A retained index still warns; the dropped ACL names are not part of the check."""
    import logging

    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    idx = f"{store.table}_embedding_hnsw_idx"
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        await conn.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(idx)))
    caplog.set_level(logging.WARNING, logger="openrag.indexing.pgvector")
    await PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=store.table)._ensure_schema()
    messages = [r.getMessage() for r in caplog.records]
    assert any(idx in m and "missing" in m for m in messages)
    assert not any(name in m for m in messages for name in ("acl_users_idx", "acl_groups_idx"))


async def test_table_with_the_old_acl_indexes_opens_and_keeps_them(caplog) -> None:  # type: ignore[no-untyped-def]
    """An existing table (built before this change) still has the two indexes;
    startup is check-only, so it opens cleanly and leaves them alone (FR-005)."""
    import logging

    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_old_acl_idx_{uuid.uuid4().hex[:8]}"
    s = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table, max_pool_size=2)
    await s.open()
    await s.close()
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        for col in ("acl_users", "acl_groups"):
            await conn.execute(
                sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} USING gin ({})").format(
                    sql.Identifier(f"{table}_{col}_idx"),
                    sql.Identifier(table),
                    sql.Identifier(col),
                )
            )
    caplog.set_level(logging.WARNING, logger="openrag.indexing.pgvector")
    try:
        again = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table)
        await again.open()
        await again.close()
        assert not [r for r in caplog.records if table in r.getMessage()]
        assert {f"{table}_acl_users_idx", f"{table}_acl_groups_idx"} <= await _index_names(table)
    finally:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


# --- Spec 001 (connector access): restricted sources stay hidden (FR-003, FR-008, FR-010)


def _member() -> Principal:
    return Principal(user_id="carol", groups={"payments"})


async def _ingest_two_sources(store, restricted, public, restricted_access):  # type: ignore[no-untyped-def]
    from openrag.chunking import TextChunker
    from openrag.connectors import build_connector
    from openrag.core.config import AccessConfig, SourceConfig
    from openrag.core.models import SourceType
    from openrag.worker.pipeline import ingest

    for name, path, access in (
        ("ledger", restricted, restricted_access),
        ("lunch", public, {"public": True}),
    ):
        src = SourceConfig(
            type=SourceType.FILES,
            name=name,
            options={"path": str(path)},
            access=AccessConfig(**access),
        )
        await ingest(build_connector(src), TextChunker(), [store])


def _searchers(store):  # type: ignore[no-untyped-def]
    from openrag.retrieval import HybridRetriever

    kw = store.keyword_searcher()
    return {"vector": store, "keyword": kw, "hybrid": HybridRetriever([store, kw])}


@pytest.mark.parametrize("mode", ["vector", "keyword", "hybrid"])
async def test_restricted_source_is_hidden_from_outsiders(store, two_sources, mode) -> None:  # type: ignore[no-untyped-def]
    from conftest import PUBLIC_TEXT, RESTRICTED_TEXT

    restricted, public = two_sources
    await _ingest_two_sources(
        store, restricted, public, {"users": ["alice"], "groups": ["payments"]}
    )
    searcher = _searchers(store)[mode]

    async def found(p: Principal, query: str) -> list[str]:
        return [h.chunk.content for h in await searcher.search(query, p, 10)]

    for allowed in (_member(), Principal(user_id="alice")):
        assert any(RESTRICTED_TEXT in c for c in await found(allowed, "ledger reconciliation"))
    for denied in (Principal(user_id="bob", groups={"eng"}), Principal(user_id="anonymous")):
        hits = await found(denied, "ledger reconciliation payments vault")
        assert not any(RESTRICTED_TEXT in c for c in hits)
        assert any(PUBLIC_TEXT in c for c in await found(denied, "lunch menu"))


@pytest.mark.parametrize("mode", ["vector", "keyword", "hybrid"])
async def test_members_get_the_same_results_as_when_public(two_sources, mode) -> None:  # type: ignore[no-untyped-def]
    """SC-005: restricting a source costs authorized users nothing."""
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    restricted, public = two_sources
    results = []
    for access in ({"public": True}, {"groups": ["payments"]}):
        table = f"test_sc5_{uuid.uuid4().hex[:8]}"
        s = PgVectorStore(PG_URL, HashEmbedder(dimensions=64), table=table, max_pool_size=2)
        await s.open()
        try:
            await _ingest_two_sources(s, restricted, public, access)
            hits = await _searchers(s)[mode].search("ledger reconciliation", _member(), 10)
            results.append([(h.chunk.id, round(h.score, 6)) for h in hits])
        finally:
            await s.close()
            async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
                await conn.execute(
                    sql.SQL("DROP TABLE {}, {}").format(
                        sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                    )
                )
    assert results[0] == results[1] and results[0]


@pytest.mark.parametrize("mode", ["vector", "keyword", "hybrid"])
async def test_hidden_rows_do_not_shrink_visible_results(store, mode) -> None:  # type: ignore[no-untyped-def]
    """FR-008: many hidden chunks closer to the query than the visible ones.

    Proves hidden rows are never returned and don't cost an outsider visible results.
    At this size the planner uses a sequential scan, not the HNSW index, so this does
    not exercise HNSW post-filtering or `hnsw.iterative_scan`; that is covered by
    `test_hidden_rows_do_not_shrink_results_through_hnsw_index_path` (#27).
    """
    hidden = [
        chunk(f"h{i}", f"hd{i}", f"vault ledger reconciliation entry {i}", ACL(groups={"payments"}))
        for i in range(300)
    ]
    visible = [
        chunk(f"v{i}", f"vd{i}", f"ledger notes for the public wiki page {i}", ACL(public=True))
        for i in range(5)
    ]
    await store.upsert(hidden + visible)
    hits = await _searchers(store)[mode].search(
        "vault ledger reconciliation", Principal(user_id="bob"), 5
    )
    assert sorted(h.chunk.id for h in hits) == [f"v{i}" for i in range(5)]


def _hnsw_force_url() -> str:
    """DSN with sequential scans disabled (so the planner takes the HNSW index path) and
    iterative scan OFF at connection start (review of #38).

    pgvector 1.0 turns iterative scan on by default, so starting with it off means only
    the store's own `SET hnsw.iterative_scan = relaxed_order` can turn it on — the test
    then fails if that line is removed. Production code stays untouched.
    """
    assert PG_URL
    sep = "&" if "?" in PG_URL else "?"
    return f"{PG_URL}{sep}options=-c%20enable_seqscan%3Doff%20-c%20hnsw.iterative_scan%3Doff"


def _pgvector_supports_iterative_scan() -> bool:
    """True when the installed pgvector has hnsw.iterative_scan (>= 0.8; research R4)."""
    from psycopg import Connection
    from psycopg.rows import tuple_row

    assert PG_URL
    with Connection.connect(PG_URL, autocommit=True, row_factory=tuple_row) as conn:
        row = conn.execute(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        ).fetchone()
    if not row or not row[0]:
        return False
    major, minor = (int(part) for part in str(row[0]).split(".")[:2])
    return (major, minor) >= (0, 8)


async def test_hidden_rows_do_not_shrink_results_through_hnsw_index_path() -> None:
    """Spec 008 (#27): the approximate path, where post-filtering can drop hidden
    neighbours and leave an outsider with fewer than top_k results.

    Forced setup: sequential scans off, so the plan is an HNSW index scan; 200 hidden
    rows identical to the query (distance 0) sit closer than 5 visible rows; ef_search
    is 10. With iterative scan on the scan keeps expanding until the 5 visible rows are
    found; with it off the result is empty -- the regression this test exists to catch.
    """
    import numpy as np
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_hnsw_path_{uuid.uuid4().hex[:8]}"
    s = PgVectorStore(
        _hnsw_force_url(), HashEmbedder(dimensions=64), table=table, max_pool_size=1, ef_search=10
    )
    await s.open()
    try:
        if not _pgvector_supports_iterative_scan():  # FR-006
            pytest.skip("hnsw.iterative_scan needs pgvector >= 0.8 (research R4)")
        hidden = [
            chunk(f"h{i}", f"hd{i}", "ledger reconciliation", ACL(groups={"payments"}))
            for i in range(200)
        ]
        visible = [chunk(f"v{i}", f"vd{i}", f"banana doc {i}", ACL(public=True)) for i in range(5)]
        await s.upsert(hidden + visible)

        # FR-001: the plan really is the HNSW index scan, not a sequential scan.
        # Uses the store's own ACL clause, so the check stays in step with the query.
        from openrag.indexing.pgvector import _ACL_CLAUSE

        [q] = await s.embedder.embed(["ledger reconciliation"])
        async with s.pool.connection() as conn:
            plan = await (
                await conn.execute(
                    sql.SQL(
                        "EXPLAIN (COSTS OFF) SELECT id FROM {table} WHERE "
                        + _ACL_CLAUSE
                        + " ORDER BY embedding <=> %(q)s LIMIT 5"
                    ).format(table=sql.Identifier(table)),
                    {"user": "bob", "groups": [], "q": np.asarray(q, dtype=np.float32)},
                )
            ).fetchall()
        lines = [row[0] for row in plan]
        assert any(f"{table}_embedding_hnsw_idx" in line for line in lines), lines
        assert not any("Seq Scan" in line for line in lines), lines

        # FR-002: an outsider gets all five visible rows, and no hidden row
        hits = await s.search("ledger reconciliation", Principal(user_id="bob"), 5)
        assert sorted(h.chunk.id for h in hits) == [f"v{i}" for i in range(5)]
        assert all(h.chunk.acl.public for h in hits)
    finally:
        await s.close()
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


async def test_hnsw_filtered_search_shrinks_without_iterative_scan() -> None:
    """FR-003: the same forced-HNSW setup with iterative scan off returns no visible
    rows. This is the regression the HNSW-path test exists to catch, and it keeps that
    test honest: if the setup ever stops depending on iterative scan, this test fails.
    """
    import numpy as np
    from psycopg import AsyncConnection, sql

    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_hnsw_off_{uuid.uuid4().hex[:8]}"
    s = PgVectorStore(
        _hnsw_force_url(), HashEmbedder(dimensions=64), table=table, max_pool_size=1, ef_search=10
    )
    await s.open()
    try:
        if not _pgvector_supports_iterative_scan():
            pytest.skip("hnsw.iterative_scan needs pgvector >= 0.8 (research R4)")
        hidden = [
            chunk(f"h{i}", f"hd{i}", "ledger reconciliation", ACL(groups={"payments"}))
            for i in range(200)
        ]
        visible = [chunk(f"v{i}", f"vd{i}", f"banana doc {i}", ACL(public=True)) for i in range(5)]
        await s.upsert(hidden + visible)
        [q] = await s.embedder.embed(["ledger reconciliation"])
        async with s.pool.connection() as conn:
            await conn.execute("SET hnsw.iterative_scan = off")
            rows = await (
                await conn.execute(
                    sql.SQL(
                        "SELECT id FROM {table} WHERE "
                        "(acl_public OR %s = ANY(acl_users) OR acl_groups && %s::text[]) "
                        "ORDER BY embedding <=> %s LIMIT 5"
                    ).format(table=sql.Identifier(table)),
                    ("bob", [], np.asarray(q, dtype=np.float32)),
                )
            ).fetchall()
        assert [r[0] for r in rows] == []
    finally:
        await s.close()
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


async def test_access_change_rewrites_acl_of_unchanged_rows(store, two_sources) -> None:  # type: ignore[no-untyped-def]
    """US3 on Postgres: every row of the source gets the new ACL on the next sync."""
    from psycopg import AsyncConnection, sql

    from openrag.chunking import TextChunker
    from openrag.connectors import build_connector
    from openrag.core.config import AccessConfig, SourceConfig
    from openrag.core.models import SourceType
    from openrag.worker.pipeline import ingest

    restricted, _ = two_sources

    def conn(**access):  # type: ignore[no-untyped-def]
        return build_connector(
            SourceConfig(
                type=SourceType.FILES,
                name="ledger",
                options={"path": str(restricted)},
                access=AccessConfig(**access),
            )
        )

    first = await ingest(conn(public=True), TextChunker(), [store])
    second = await ingest(conn(groups=["payments"]), TextChunker(), [store], since=first.cursor)
    assert second.documents == first.documents == 1

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL) as c:
        rows = await (
            await c.execute(
                sql.SQL("SELECT acl_public, acl_groups FROM {} WHERE id LIKE 'ledger:%%'").format(
                    sql.Identifier(store.table)
                )
            )
        ).fetchall()
    assert rows and all(r == (False, ["payments"]) for r in rows)
    hits = await store.search("ledger reconciliation", Principal(user_id="bob"), 10)
    assert hits == []


# --- Spec 005 (#22): the embedding model is recorded and checked


class _Named(HashEmbedder):
    """Same vectors as HashEmbedder, but claims another model identity."""

    def __init__(self, identity: str, dimensions: int = 64) -> None:
        super().__init__(dimensions=dimensions)
        self.identity = identity  # type: ignore[misc]


@asynccontextmanager
async def _table():  # type: ignore[no-untyped-def]
    from psycopg import AsyncConnection, sql

    assert PG_URL
    name = f"test_model_{uuid.uuid4().hex[:8]}"
    try:
        yield name
    finally:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            for t in (name, f"{name}_sync_state"):
                await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(t)))


async def _embedding_comment(table: str) -> str | None:
    from psycopg import AsyncConnection

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL) as conn:
        row = await (
            await conn.execute(
                "SELECT col_description(attrelid, attnum) FROM pg_attribute "
                "WHERE attrelid = to_regclass(quote_ident(%s)) AND attname = 'embedding'",
                (table,),
            )
        ).fetchone()
    return row[0] if row else None


async def _open(table: str, embedder) -> None:  # type: ignore[no-untyped-def]
    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    s = PgVectorStore(PG_URL, embedder, table=table, max_pool_size=2)
    await s.open()
    await s.close()


async def test_new_table_records_the_model_and_same_model_reopens(caplog) -> None:  # type: ignore[no-untyped-def]
    import logging

    caplog.set_level(logging.WARNING, logger="openrag.indexing.pgvector")
    async with _table() as t:
        await _open(t, HashEmbedder(dimensions=64))
        assert await _embedding_comment(t) == "openrag:embedder=hash"
        await _open(t, HashEmbedder(dimensions=64))
        assert not [r for r in caplog.records if t in r.getMessage()]


@pytest.mark.parametrize(
    ("built_with", "now"),
    [("openai/model-a", "openai/model-b"), ("openai/same-name", "azure/same-name")],
)
async def test_changed_model_of_the_same_size_is_refused(built_with: str, now: str) -> None:
    from openrag.indexing.pgvector import SchemaMismatchError

    async with _table() as t:
        await _open(t, _Named(built_with))
        with pytest.raises(SchemaMismatchError) as exc:
            await _open(t, _Named(now))
        msg = str(exc.value)
        assert built_with in msg and now in msg and "DROP TABLE" in msg


async def test_size_and_model_changed_are_reported_together() -> None:
    from openrag.indexing.pgvector import SchemaMismatchError

    async with _table() as t:
        await _open(t, _Named("openai/model-a", dimensions=64))
        with pytest.raises(SchemaMismatchError) as exc:
            await _open(t, _Named("openai/model-b", dimensions=32))
        msg = str(exc.value)
        assert "64" in msg and "32" in msg and "openai/model-a" in msg and "openai/model-b" in msg


async def test_table_without_a_model_record_warns_and_is_left_alone(caplog) -> None:  # type: ignore[no-untyped-def]
    """Spec 005 US2 (clarified B): older tables start, with a warning, unchanged."""
    import logging

    from psycopg import AsyncConnection, sql

    assert PG_URL
    caplog.set_level(logging.WARNING, logger="openrag.indexing.pgvector")
    async with _table() as t:
        await _open(t, HashEmbedder(dimensions=64))
        async with await AsyncConnection.connect(
            PG_URL, autocommit=True
        ) as conn:  # simulate old table
            await conn.execute(
                sql.SQL("COMMENT ON COLUMN {}.embedding IS NULL").format(sql.Identifier(t))
            )
        await _open(t, _Named("openai/anything"))
        warnings = [r.getMessage() for r in caplog.records if t in r.getMessage()]
        assert (
            len(warnings) == 1
            and "can't be detected" in warnings[0]
            and "sync again" in warnings[0]
        )
        assert await _embedding_comment(t) is None


async def test_overwritten_model_record_gets_its_own_warning(caplog) -> None:  # type: ignore[no-untyped-def]
    """Review of #35: a foreign comment isn't an 'old table'; say it was overwritten."""
    import logging

    from psycopg import AsyncConnection, sql

    assert PG_URL
    caplog.set_level(logging.WARNING, logger="openrag.indexing.pgvector")
    async with _table() as t:
        await _open(t, HashEmbedder(dimensions=64))
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(
                sql.SQL("COMMENT ON COLUMN {}.embedding IS 'my notes about vectors'").format(
                    sql.Identifier(t)
                )
            )
        await _open(t, _Named("openai/other-model"))
        [msg] = [r.getMessage() for r in caplog.records if t in r.getMessage()]
        assert "overwritten" in msg and "my notes about vectors" in msg and "sync again" in msg
        assert "created before" not in msg


def test_failed_resync_leaves_indexed_rows_untouched(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Spec 004 FR-006: a sync that fails on a missing folder writes nothing."""
    import shutil

    from fastapi.testclient import TestClient
    from psycopg import connect, sql

    from openrag.api.app import create_app
    from openrag.core.config import (
        AccessConfig,
        EmbeddingConfig,
        OpenRAGConfig,
        SourceConfig,
        StoreConfig,
    )
    from openrag.core.models import SourceType

    assert PG_URL
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text("# A\n\nalpha reconciliation")
    (folder / "b.md").write_text("# B\n\nbeta reconciliation")
    table = f"test_fail_{uuid.uuid4().hex[:8]}"
    cfg = OpenRAGConfig(
        embeddings=EmbeddingConfig(dimensions=64),
        vector_store=StoreConfig(type="pgvector", url=PG_URL, table=table),
        keyword_store=StoreConfig(type="postgres"),
        sources=[
            SourceConfig(
                type=SourceType.FILES,
                name="docs",
                options={"path": str(folder)},
                access=AccessConfig(public=True),
            )
        ],
    )

    def rows() -> list[tuple[str, str]]:
        with connect(PG_URL) as conn:
            q = sql.SQL("SELECT id, content FROM {} ORDER BY id").format(sql.Identifier(table))
            return conn.execute(q).fetchall()  # type: ignore[return-value]

    try:
        with TestClient(create_app(cfg)) as c:
            assert c.post("/v1/sources/docs/sync").status_code == 200
            before = rows()
            shutil.rmtree(folder)
            assert c.post("/v1/sources/docs/sync?full=true").status_code == 409
            assert rows() == before and len(before) == 2
    finally:
        with connect(PG_URL, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


async def test_git_repo_with_binary_files_syncs_and_text_is_searchable(store, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Spec 002 FR-009 / SC-001: a binary file must not fail the sync (Postgres rejects NUL)."""
    import subprocess

    from openrag.chunking import TextChunker
    from openrag.connectors import build_connector
    from openrag.core.config import AccessConfig, SourceConfig
    from openrag.core.models import SourceType
    from openrag.worker.pipeline import ingest

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "notes.md").write_text("# Notes\n\nThe quokka ledger reconciliation.\n")
    (repo / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    conn = build_connector(
        SourceConfig(
            type=SourceType.GIT,
            name="repo",
            options={"path": str(repo)},
            access=AccessConfig(public=True),
        )
    )
    result = await ingest(conn, TextChunker(), [store])
    assert result.documents == 1
    hits = await store.search("quokka ledger", Principal(user_id="anyone"), 5)
    assert hits and "quokka ledger" in hits[0].chunk.content


def test_query_end_to_end_on_pgvector_respects_permissions(two_sources) -> None:  # type: ignore[no-untyped-def]
    """Spec 003 FR-015: the whole /v1/query path on real pgvector, with a fake model."""
    from conftest import RESTRICTED_TEXT, FakeLLM
    from fastapi.testclient import TestClient
    from psycopg import connect, sql

    from openrag.api.app import create_app
    from openrag.core.config import (
        AccessConfig,
        EmbeddingConfig,
        OpenRAGConfig,
        SourceConfig,
        StoreConfig,
    )
    from openrag.core.models import SourceType

    assert PG_URL
    restricted, public = two_sources
    table = f"test_query_{uuid.uuid4().hex[:8]}"
    cfg = OpenRAGConfig(
        embeddings=EmbeddingConfig(dimensions=64),
        vector_store=StoreConfig(type="pgvector", url=PG_URL, table=table),
        keyword_store=StoreConfig(type="postgres"),
        sources=[
            SourceConfig(
                type=SourceType.FILES,
                name="ledger",
                options={"path": str(restricted)},
                access=AccessConfig(groups={"payments"}),
            ),
            SourceConfig(
                type=SourceType.FILES,
                name="lunch",
                options={"path": str(public)},
                access=AccessConfig(public=True),
            ),
        ],
    )
    llm = FakeLLM("See [1] and [2].")
    question = {"question": "ledger reconciliation payments vault lunch menu"}
    try:
        with TestClient(create_app(cfg, llm=llm)) as c:
            c.post("/v1/sources/ledger/sync")
            c.post("/v1/sources/lunch/sync")
            outsider = c.post("/v1/query", json=question, headers={"X-OpenRAG-User": "bob"}).json()
            assert RESTRICTED_TEXT not in llm.calls[-1][1]
            assert all(not x["document_id"].startswith("ledger:") for x in outsider["citations"])
            member = c.post(
                "/v1/query",
                json=question,
                headers={"X-OpenRAG-User": "carol", "X-OpenRAG-Groups": "payments"},
            ).json()
            assert RESTRICTED_TEXT in llm.calls[-1][1]
            assert any(x["document_id"].startswith("ledger:") for x in member["citations"])
    finally:
        with connect(PG_URL, autocommit=True) as conn:
            conn.execute(
                sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                    sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
                )
            )


async def test_search_filters_by_source_in_the_query(store) -> None:  # type: ignore[no-untyped-def]
    """Review of #31: a small source isn't crowded out by a big one when filtering."""
    big = [
        chunk(
            f"big:n{i}#0",
            f"big:n{i}",
            f"ledger reconciliation quarterly report {i}",
            ACL(public=True),
        )
        for i in range(80)
    ]
    small = [
        chunk("small:a#0", "small:a", "ledger reconciliation by the vault team", ACL(public=True))
    ]
    await store.upsert(big + small)
    anyone = Principal(user_id="x")
    for searcher in (store, store.keyword_searcher()):
        hits = await searcher.search(
            "ledger reconciliation quarterly report", anyone, 5, sources=["small"]
        )
        assert [h.chunk.id for h in hits] == ["small:a#0"]
        assert len(await searcher.search("ledger reconciliation", anyone, 5, sources=None)) == 5


# --- Spec 013: document_chunks on real pgvector --------------------------------------------


async def test_document_chunks_filters_by_acl_and_orders_by_position(store) -> None:  # type: ignore[no-untyped-def]
    await store.upsert(
        [
            Chunk(
                id="d#2", document_id="docs:d", position=2, content="third", acl=ACL(public=True)
            ),
            Chunk(
                id="d#0", document_id="docs:d", position=0, content="first", acl=ACL(public=True)
            ),
            Chunk(
                id="d#1", document_id="docs:d", position=1, content="second", acl=ACL(public=True)
            ),
            Chunk(
                id="s#0",
                document_id="docs:secret",
                position=0,
                content="secret",
                acl=ACL(groups={"payments"}),
            ),
        ]
    )
    bob = Principal(user_id="bob")
    got = await store.document_chunks("docs:d", bob)
    assert [c.id for c in got] == ["d#0", "d#1", "d#2"]
    assert await store.document_chunks("docs:secret", bob) == []
    member = Principal(user_id="carol", groups={"payments"})
    assert [c.content for c in await store.document_chunks("docs:secret", member)] == ["secret"]
    assert await store.document_chunks("docs:missing", bob) == []


async def test_sync_state_table_lives_and_dies_with_the_chunk_table() -> None:
    """Spec 006 R2 / FR-004: a new index starts with no positions; a restart keeps them."""
    from psycopg import AsyncConnection, sql

    from openrag.core.interfaces import SyncState
    from openrag.indexing.pgvector import PgVectorStore

    assert PG_URL
    table = f"test_state_{uuid.uuid4().hex[:8]}"
    state_table = f"{table}_sync_state"

    def new_store() -> PgVectorStore:
        return PgVectorStore(PG_URL, HashEmbedder(dimensions=16), table=table, max_pool_size=2)

    async def drop(name: str) -> None:
        async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
            await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(name)))

    try:
        s = new_store()
        await s.open()
        assert await s.sync_state().all() == {}  # created with the chunk table
        async with s.sync_state().lock("docs") as lease:
            await lease.save(SyncState(source="docs", cursor="42"))
        await s.close()

        s = new_store()  # normal restart: rows untouched
        await s.open()
        assert (await s.sync_state().get("docs")).cursor == "42"  # type: ignore[union-attr]
        await s.close()

        await drop(table)  # rebuild: drop the chunk table only
        s = new_store()
        await s.open()
        assert await s.sync_state().all() == {}  # the leftover state was reset
        await s.close()

        await drop(state_table)  # existing chunk table without a state table
        s = new_store()
        await s.open()
        assert await s.sync_state().all() == {}
        async with s.sync_state().lock("docs") as lease:
            await lease.save(SyncState(source="docs", cursor="7"))
        assert (await s.sync_state().get("docs")).cursor == "7"  # type: ignore[union-attr]
        await s.close()
    finally:
        await drop(table)
        await drop(state_table)


# -- Keyword search on large tables (spec 015, #15) ----------------------------------
# Whether a word is "common" comes from the planner statistics for the tsv column, so
# these tests ANALYZE their table. The candidate pool is shrunk so a few hundred rows
# exercise the caps.


def kw_chunk(
    cid: str, text: str, acl: ACL | None = None, doc: str = "docs:d", heading: str = ""
) -> Chunk:
    return Chunk(
        id=cid,
        document_id=doc,
        position=0,
        content=text,
        acl=acl or ACL(public=True),
        metadata={"breadcrumb": heading} if heading else {},
    )


async def analyze(store) -> None:  # type: ignore[no-untyped-def]
    from psycopg import AsyncConnection, sql

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        await conn.execute(sql.SQL("ANALYZE {}").format(sql.Identifier(store.table)))


def ids_of(hits) -> list[str]:  # type: ignore[no-untyped-def]
    return [h.chunk.id for h in hits]


async def test_rare_word_rows_win_over_common_word_repeats(store) -> None:  # type: ignore[no-untyped-def]
    # "service" is in every row, many times in the fillers; "zebra" only in three rows.
    filler = [kw_chunk(f"f{i:03d}", "service " * 20 + f"filler{i}") for i in range(600)]
    rare = [kw_chunk(f"z{i}", f"service zebra note{i}") for i in range(3)]
    await store.upsert(filler + rare)
    await analyze(store)
    who = Principal(user_id="x")

    hits = await store.search_keyword("service zebra", who, 3)
    assert sorted(ids_of(hits)) == ["z0", "z1", "z2"]  # K4, K6a
    # With room for more, the rare-word rows still come first, then common-word rows.
    hits = await store.search_keyword("service zebra", who, 10)
    assert sorted(ids_of(hits)[:3]) == ["z0", "z1", "z2"] and len(hits) == 10  # K3, K5


async def test_common_word_only_question_returns_rows_with_every_word(  # type: ignore[no-untyped-def]
    store, monkeypatch
) -> None:
    import openrag.indexing.pgvector as pgv

    monkeypatch.setattr(pgv, "_KEYWORD_POOL", 20)
    rows = [kw_chunk("zz-heading", "alpha beta tail", heading="Alpha beta")]
    rows += [kw_chunk(f"r{i:03d}", f"alpha beta extra{i}") for i in range(150)]
    rows += [kw_chunk(f"a{i:03d}", f"alpha only{i}") for i in range(100)]
    await store.upsert(rows)
    await analyze(store)

    hits = await store.search_keyword("alpha beta", Principal(user_id="x"), 10)
    assert len(hits) == 10  # spec US1 scenario 3
    assert all({"alpha", "beta"} <= set(h.chunk.content.split()) for h in hits)  # K6b
    # Among the candidates, a heading match still ranks first (FR-002).
    assert ids_of(hits)[0] == "zz-heading"


async def test_never_analysed_table_behaves_like_the_or_query(store) -> None:  # type: ignore[no-untyped-def]
    from psycopg import AsyncConnection, sql

    from benchmarks.keyword_search import BASELINE_SQL

    assert PG_URL
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        await conn.execute(
            sql.SQL("ALTER TABLE {} SET (autovacuum_enabled = false)").format(
                sql.Identifier(store.table)
            )
        )
    rows = [kw_chunk(f"r{i:03d}", "service " * (i % 5 + 1) + f"word{i % 7}") for i in range(120)]
    await store.upsert(rows)
    who = Principal(user_id="x")
    text = "service word3"
    hits = await store.search_keyword(text, who, 15)
    params = {"text": text, "user": "x", "groups": [], "sources": None, "k": 15}
    stmt = sql.SQL(BASELINE_SQL).format(
        table=sql.Identifier(store.table), cfg=sql.Literal(store.text_search_config)
    )
    async with await AsyncConnection.connect(PG_URL, autocommit=True) as conn:
        expected = [r[0] for r in await (await conn.execute(stmt, params)).fetchall()]
    assert ids_of(hits) == expected


async def test_narrow_access_still_gets_every_visible_match(  # type: ignore[no-untyped-def]
    store, monkeypatch
) -> None:
    import openrag.indexing.pgvector as pgv

    monkeypatch.setattr(pgv, "_KEYWORD_POOL", 20)
    hidden = [kw_chunk(f"h{i:03d}", "service request", ACL(groups={"other"})) for i in range(300)]
    hidden += [kw_chunk(f"z{i}", "service zebra", ACL(groups={"other"})) for i in range(5)]
    mine = [kw_chunk(f"m{i:02d}", f"service note{i}", ACL(groups={"few"})) for i in range(30)]
    await store.upsert(hidden + mine)
    await analyze(store)
    few = Principal(user_id="nora", groups={"few"})

    # "zebra" (rare) is only in hidden rows; the user still gets min(k, visible matches).
    hits = await store.search_keyword("service zebra", few, 10)
    assert len(hits) == 10 and all(h.chunk.id.startswith("m") for h in hits)  # K2, K3
    hits = await store.search_keyword("service zebra", few, 50)
    assert sorted(ids_of(hits)) == sorted(c.id for c in mine)
    # Nobody who sees nothing gets nothing, and no hidden row.
    assert await store.search_keyword("service zebra", Principal(user_id="zed"), 10) == []


async def test_small_source_filter_gets_its_matches(store, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import openrag.indexing.pgvector as pgv

    monkeypatch.setattr(pgv, "_KEYWORD_POOL", 20)
    rows = [kw_chunk(f"d{i:03d}", "service request", doc=f"docs:{i}") for i in range(300)]
    rows += [kw_chunk(f"t{i}", f"service tiny{i}", doc=f"tiny:{i}") for i in range(5)]
    await store.upsert(rows)
    await analyze(store)

    hits = await store.search_keyword("service request", Principal(user_id="x"), 10, ["tiny"])
    assert sorted(ids_of(hits)) == [f"t{i}" for i in range(5)]  # K2, K3


async def test_ranking_prefers_more_words_and_headings(store) -> None:  # type: ignore[no-untyped-def]
    await store.upsert(
        [
            kw_chunk("three", "alpha beta gamma"),
            kw_chunk("two", "alpha beta"),
            kw_chunk("one", "alpha"),
            kw_chunk("head", "filler text", heading="alpha"),
            kw_chunk("tie-b", "beta delta"),
            kw_chunk("tie-a", "beta delta"),
        ]
        + [kw_chunk(f"n{i:03d}", f"unrelated{i}") for i in range(100)]
    )
    await analyze(store)
    who = Principal(user_id="x")
    ids = ids_of(await store.search_keyword("alpha beta gamma", who, 10))
    assert ids.index("three") < ids.index("two") < ids.index("one")  # K5
    assert ids.index("head") < ids.index("one")  # heading (weight A) over body
    ties = ids_of(await store.search_keyword("delta", who, 10))
    assert ties == ["tie-a", "tie-b"]  # equal scores come back in id order
    assert await store.search_keyword("the and of", who, 10) == []  # K1


async def test_rare_word_rows_rank_above_rows_with_several_common_words(store) -> None:  # type: ignore[no-untyped-def]
    # FR-003: fillers match three common words, the zebra rows only the rare one; without
    # IDF, ts_rank alone would put the fillers first.
    # 3 of 603 rows: "zebra" is below the 1% common cutoff.
    filler = [kw_chunk(f"f{i:03d}", f"service request account filler{i}") for i in range(600)]
    rare = [kw_chunk(f"z{i}", f"zebra note{i}") for i in range(3)]
    await store.upsert(filler + rare)
    await analyze(store)
    hits = await store.search_keyword("service request account zebra", Principal(user_id="x"), 10)
    assert sorted(ids_of(hits)[:3]) == ["z0", "z1", "z2"]
    assert len(hits) == 10


async def test_long_common_question_prefers_rows_with_its_least_common_words(  # type: ignore[no-untyped-def]
    store, monkeypatch
) -> None:
    import openrag.indexing.pgvector as pgv

    monkeypatch.setattr(pgv, "_KEYWORD_POOL", 20)
    # All five words are common; no row has all of them. Rows with the two least common
    # ("delta", "omega") must be found even though 300 rows have the most common ones.
    rows = [kw_chunk(f"a{i:03d}", f"alpha beta gamma pad{i}") for i in range(300)]
    rows += [kw_chunk(f"d{i:02d}", f"delta omega pad{i}") for i in range(12)]
    rows += [kw_chunk(f"p{i:03d}", f"delta pad{i}") for i in range(10)]
    rows += [kw_chunk(f"q{i:03d}", f"omega pad{i}") for i in range(10)]
    await store.upsert(rows)
    await analyze(store)
    hits = await store.search_keyword("alpha beta gamma delta omega", Principal(user_id="x"), 10)
    assert len(hits) == 10
    assert {f"d{i:02d}" for i in range(12)} & set(ids_of(hits))


async def test_rows_found_by_two_tiers_count_once(store, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import openrag.indexing.pgvector as pgv

    monkeypatch.setattr(pgv, "_KEYWORD_POOL", 20)
    # 6 rows have the rare word and both common words (found by the rare tier and the
    # every-word tier); 600 rows have one common word. With k=10 the fill tier must still
    # run, because only 6 distinct rows were found before it.
    rows = [kw_chunk(f"b{i}", f"zebra alpha beta both{i}") for i in range(6)]
    rows += [kw_chunk(f"a{i:03d}", f"alpha pad{i}") for i in range(300)]
    rows += [kw_chunk(f"c{i:03d}", f"beta pad{i}") for i in range(300)]
    await store.upsert(rows)
    await analyze(store)
    hits = await store.search_keyword("alpha beta zebra", Principal(user_id="x"), 10)
    assert len(hits) == 10  # K3
    assert sorted(ids_of(hits)[:6]) == [f"b{i}" for i in range(6)]
