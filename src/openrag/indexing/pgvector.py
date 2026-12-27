"""PostgreSQL + pgvector chunk store, with Postgres full-text search on the same table.

Each chunk is one row holding its text, metadata, ACL, embedding and a generated
`tsvector`. Vector search (``search``) and keyword search (``search_keyword``, or the
``keyword_searcher()`` adapter) read the same rows, so a chunk is written once.
Permissions are enforced in the SQL WHERE clause, so rows the caller cannot see are never
returned.

Requires the `postgres` extra: pip install "openrag[postgres]".
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from openrag.core.interfaces import Embedder
from openrag.core.models import ACL, Chunk, Principal, ScoredChunk

try:
    import numpy as np
    from pgvector.psycopg import register_vector_async
    from psycopg import AsyncConnection, sql
    from psycopg.types.json import Jsonb
    from psycopg_pool import AsyncConnectionPool
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        'PgVectorStore needs the postgres extra: pip install "openrag[postgres]"'
    ) from exc

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS {table} (
    id           text PRIMARY KEY,
    document_id  text NOT NULL,
    position     integer NOT NULL,
    parent_id    text,
    content      text NOT NULL,
    metadata     jsonb NOT NULL DEFAULT '{{}}',
    entities     text[] NOT NULL DEFAULT '{{}}',
    acl_public   boolean NOT NULL DEFAULT false,
    acl_users    text[] NOT NULL DEFAULT '{{}}',
    acl_groups   text[] NOT NULL DEFAULT '{{}}',
    embedding    vector({dim}) NOT NULL,
    updated_at   timestamptz NOT NULL DEFAULT now()
);
-- Adds full-text search to tables created before it existed (a one-time table rewrite).
ALTER TABLE {table} ADD COLUMN IF NOT EXISTS tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector({ts_config}::regconfig, coalesce(metadata->>'breadcrumb', '')), 'A')
    || setweight(to_tsvector({ts_config}::regconfig, content), 'B')
) STORED;
CREATE INDEX IF NOT EXISTS {doc_idx} ON {table} (document_id);
CREATE INDEX IF NOT EXISTS {users_idx} ON {table} USING gin (acl_users);
CREATE INDEX IF NOT EXISTS {groups_idx} ON {table} USING gin (acl_groups);
CREATE INDEX IF NOT EXISTS {hnsw_idx} ON {table} USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS {tsv_idx} ON {table} USING gin (tsv);
"""

_ACL_CLAUSE = """(acl_public
       OR %(user)s = ANY (acl_users)
       OR acl_groups && %(groups)s::text[])"""

_COLUMNS = """id, document_id, position, parent_id, content, metadata, entities,
       acl_public, acl_users, acl_groups"""


class PgVectorStore:
    """Chunk store backed by a pgvector table with an HNSW cosine index.

    Call ``open()`` before use and ``close()`` when done (the API does this on startup
    and shutdown). ``open()`` creates the extension, table and indexes if missing.
    """

    def __init__(
        self,
        dsn: str,
        embedder: Embedder,
        table: str = "openrag_chunks",
        min_pool_size: int = 1,
        max_pool_size: int = 10,
        ef_search: int = 100,
        text_search_config: str = "english",
    ) -> None:
        self.dsn = dsn
        self.text_search_config = text_search_config
        self.embedder = embedder
        self.table = table
        self.ef_search = ef_search
        self._min, self._max = min_pool_size, max_pool_size
        self._pool: AsyncConnectionPool[AsyncConnection[Any]] | None = None
        self._iterative_scan = False

    # -- lifecycle -----------------------------------------------------------------

    async def open(self) -> None:
        if self._pool is not None:
            return
        await self._ensure_schema()
        self._pool = AsyncConnectionPool(
            self.dsn,
            min_size=self._min,
            max_size=self._max,
            configure=self._configure,
            open=False,
        )
        await self._pool.open(wait=True)

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def _configure(self, conn: AsyncConnection[Any]) -> None:
        await register_vector_async(conn)
        # ACL filters are applied after the HNSW scan. Raising ef_search, and on
        # pgvector >= 0.8 iterative scans, keeps filtered queries from returning
        # fewer than top_k rows when many neighbours are not visible to the caller.
        await conn.execute(sql.SQL("SET hnsw.ef_search = {}").format(sql.Literal(self.ef_search)))
        if self._iterative_scan:
            await conn.execute("SET hnsw.iterative_scan = relaxed_order")
        await conn.commit()

    async def _ensure_schema(self) -> None:
        dim = self.embedder.dimensions
        t = self.table
        async with await AsyncConnection.connect(self.dsn, autocommit=True) as conn:
            await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            row = await (
                await conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).fetchone()
            version = tuple(int(p) for p in row[0].split(".")[:2]) if row else (0, 0)
            self._iterative_scan = version >= (0, 8)

            existing = await (
                await conn.execute(
                    "SELECT atttypmod FROM pg_attribute "
                    "WHERE attrelid = to_regclass(quote_ident(%s)) AND attname = 'embedding'",
                    (t,),
                )
            ).fetchone()
            if existing and existing[0] != dim:
                raise ValueError(
                    f"Table {t} stores {existing[0]}-dimension embeddings but the configured "
                    f"embedder produces {dim}. Use a different table or re-index."
                )

            existing_tsv = await (
                await conn.execute(
                    "SELECT pg_get_expr(d.adbin, d.adrelid) FROM pg_attrdef d "
                    "JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum "
                    "WHERE d.adrelid = to_regclass(quote_ident(%s)) AND a.attname = 'tsv'",
                    (t,),
                )
            ).fetchone()
            # Postgres stores the config by OID and prints its canonical name (e.g.
            # "English" and "pg_catalog.english" both print as 'english'), so compare
            # canonical names, not what the user typed. Also fails fast on unknown configs.
            canonical = await (
                await conn.execute("SELECT %s::regconfig::text", (self.text_search_config,))
            ).fetchone()
            assert canonical is not None
            if existing_tsv and f"'{canonical[0]}'::regconfig" not in existing_tsv[0]:
                raise ValueError(
                    f"Table {t} was built with a different text search config than "
                    f"'{self.text_search_config}'. Use a different table or re-index."
                )

            await conn.execute(
                sql.SQL(_SCHEMA).format(
                    table=sql.Identifier(t),
                    dim=sql.Literal(dim),
                    doc_idx=sql.Identifier(f"{t}_document_id_idx"),
                    users_idx=sql.Identifier(f"{t}_acl_users_idx"),
                    groups_idx=sql.Identifier(f"{t}_acl_groups_idx"),
                    hnsw_idx=sql.Identifier(f"{t}_embedding_hnsw_idx"),
                    tsv_idx=sql.Identifier(f"{t}_tsv_idx"),
                    ts_config=sql.Literal(self.text_search_config),
                )
            )

    @property
    def pool(self) -> AsyncConnectionPool[AsyncConnection[Any]]:
        if self._pool is None:
            raise RuntimeError("PgVectorStore is not open; call `await store.open()` first")
        return self._pool

    # -- ChunkStore ----------------------------------------------------------------

    async def upsert(self, chunks: Sequence[Chunk]) -> None:
        if not chunks:
            return
        vectors = await self.embedder.embed([c.content for c in chunks])
        query = sql.SQL(
            """
            INSERT INTO {table} (id, document_id, position, parent_id, content, metadata,
                                 entities, acl_public, acl_users, acl_groups, embedding)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                document_id = EXCLUDED.document_id, position = EXCLUDED.position,
                parent_id = EXCLUDED.parent_id, content = EXCLUDED.content,
                metadata = EXCLUDED.metadata, entities = EXCLUDED.entities,
                acl_public = EXCLUDED.acl_public, acl_users = EXCLUDED.acl_users,
                acl_groups = EXCLUDED.acl_groups, embedding = EXCLUDED.embedding,
                updated_at = now()
            """
        ).format(table=sql.Identifier(self.table))
        rows = [
            (
                c.id,
                c.document_id,
                c.position,
                c.parent_id,
                c.content,
                Jsonb(c.metadata),
                c.entities,
                c.acl.public,
                sorted(c.acl.users),
                sorted(c.acl.groups),
                _vector(v),
            )
            for c, v in zip(chunks, vectors, strict=True)
        ]
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.executemany(query, rows)

    async def delete_document(self, document_id: str) -> None:
        query = sql.SQL("DELETE FROM {table} WHERE document_id = %s").format(
            table=sql.Identifier(self.table)
        )
        async with self.pool.connection() as conn:
            await conn.execute(query, (document_id,))

    async def search(self, query: str, principal: Principal, top_k: int) -> list[ScoredChunk]:
        """Vector (cosine) search."""
        [q] = await self.embedder.embed([query])
        stmt = sql.SQL(
            "SELECT " + _COLUMNS + ", 1 - (embedding <=> %(q)s) AS score "
            "FROM {table} WHERE " + _ACL_CLAUSE + " "
            "ORDER BY embedding <=> %(q)s LIMIT %(k)s"
        ).format(table=sql.Identifier(self.table))
        return await self._fetch(stmt, {"q": _vector(q)}, principal, top_k, "pgvector")

    async def search_keyword(
        self, query: str, principal: Principal, top_k: int
    ) -> list[ScoredChunk]:
        """Full-text search. Any query word may match (OR), so natural-language questions
        work; chunks matching more words, or matching in their heading, rank higher."""
        stmt = sql.SQL(
            """
            WITH q AS (
                SELECT nullif(array_to_string(array(
                    SELECT quote_literal(lexeme)
                    FROM unnest(tsvector_to_array(to_tsvector({cfg}::regconfig, %(text)s)))
                         AS lexeme
                ), ' | '), '')::tsquery AS tsq
            )
            SELECT """
            + _COLUMNS
            + """, ts_rank(tsv, q.tsq, 1) AS score
            FROM {table}, q
            WHERE q.tsq IS NOT NULL AND tsv @@ q.tsq AND """
            + _ACL_CLAUSE
            + """
            ORDER BY score DESC, id
            LIMIT %(k)s
            """
        ).format(table=sql.Identifier(self.table), cfg=sql.Literal(self.text_search_config))
        return await self._fetch(stmt, {"text": query}, principal, top_k, "pg_fts")

    def keyword_searcher(self) -> PgKeywordSearcher:
        """A searcher that runs ``search_keyword``, for use in a HybridRetriever."""
        return PgKeywordSearcher(self)

    async def _fetch(
        self,
        stmt: sql.Composed,
        params: dict[str, Any],
        principal: Principal,
        top_k: int,
        retriever: str,
    ) -> list[ScoredChunk]:
        params = {
            **params,
            "user": principal.user_id,
            "groups": sorted(principal.groups),
            "k": top_k,
        }
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(stmt, params)).fetchall()
        return [
            ScoredChunk(
                chunk=Chunk(
                    id=r[0],
                    document_id=r[1],
                    position=r[2],
                    parent_id=r[3],
                    content=r[4],
                    metadata=r[5],
                    entities=r[6],
                    acl=ACL(public=r[7], users=set(r[8]), groups=set(r[9])),
                ),
                score=float(r[10]),
                retriever=retriever,
            )
            for r in rows
        ]

    async def count(self) -> int:
        query = sql.SQL("SELECT count(*) FROM {table}").format(table=sql.Identifier(self.table))
        async with self.pool.connection() as conn:
            row = await (await conn.execute(query)).fetchone()
        return int(row[0]) if row else 0


class PgKeywordSearcher:
    """Searcher view over a PgVectorStore's full-text index. Writes go through the store."""

    def __init__(self, store: PgVectorStore) -> None:
        self.store = store

    async def search(self, query: str, principal: Principal, top_k: int) -> list[ScoredChunk]:
        return await self.store.search_keyword(query, principal, top_k)


def _vector(values: Sequence[float]) -> Any:
    return np.asarray(values, dtype=np.float32)
