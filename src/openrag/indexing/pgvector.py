"""PostgreSQL + pgvector chunk store, with Postgres full-text search on the same table.

Each chunk is one row holding its text, metadata, ACL, embedding and a `tsvector`.
Vector search (``search``) and keyword search (``search_keyword``, or the
``keyword_searcher()`` adapter) read the same rows, so a chunk is written once.
Permissions are enforced in the SQL WHERE clause, so rows the caller cannot see are never
returned.

Startup (``open()``) only runs fast, metadata-only DDL with a short lock timeout. Slow
work on existing data (filling in `tsv` for older rows, building the full-text index) runs
in the background afterwards, without blocking reads or writes; until it finishes, older
rows are simply not found by keyword search.

Requires the `postgres` extra: pip install "openrag[postgres]".
"""

from __future__ import annotations

import asyncio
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

# Only statements that are instant on an existing table: IF NOT EXISTS no-ops, or (for
# tables created before full-text search) adding a nullable column, which does not
# rewrite the table. The full-text index is built later, CONCURRENTLY.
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
    tsv          tsvector,
    updated_at   timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE {table} ADD COLUMN IF NOT EXISTS tsv tsvector;
CREATE INDEX IF NOT EXISTS {doc_idx} ON {table} (document_id);
CREATE INDEX IF NOT EXISTS {users_idx} ON {table} USING gin (acl_users);
CREATE INDEX IF NOT EXISTS {groups_idx} ON {table} USING gin (acl_groups);
CREATE INDEX IF NOT EXISTS {hnsw_idx} ON {table} USING hnsw (embedding vector_cosine_ops);
"""

# Heading breadcrumb weighted above body text. {metadata} and {content} are columns
# (backfill) or query parameters (upsert).
_TSV_EXPR = (
    "setweight(to_tsvector({cfg}::regconfig, coalesce(({metadata})->>'breadcrumb', '')), 'A')"
    " || setweight(to_tsvector({cfg}::regconfig, {content}), 'B')"
)

# The text search config a table's tsv values were built with is recorded as a comment
# on the column, so a later config change is detected instead of silently mixing stemmers.
_CONFIG_MARKER = "openrag:text_search_config="

_ACL_CLAUSE = """(acl_public
       OR %(user)s = ANY (acl_users)
       OR acl_groups && %(groups)s::text[])"""

_COLUMNS = """id, document_id, position, parent_id, content, metadata, entities,
       acl_public, acl_users, acl_groups"""


class PgVectorStore:
    """Chunk store backed by a pgvector table with an HNSW cosine index.

    Call ``open()`` before use and ``close()`` when done (the API does this on startup
    and shutdown). ``open()`` creates the extension, table and indexes if missing, then
    starts background maintenance; ``wait_for_maintenance()`` waits for it.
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
        lock_timeout: str = "5s",
        backfill_batch_size: int = 1000,
    ) -> None:
        self.dsn = dsn
        self.text_search_config = text_search_config
        self.embedder = embedder
        self.table = table
        self.ef_search = ef_search
        self.lock_timeout = lock_timeout
        self.backfill_batch_size = backfill_batch_size
        self._min, self._max = min_pool_size, max_pool_size
        self._pool: AsyncConnectionPool[AsyncConnection[Any]] | None = None
        self._iterative_scan = False
        self._maintenance: asyncio.Task[None] | None = None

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
        self._maintenance = asyncio.create_task(self._maintain_fulltext())

    async def close(self) -> None:
        if self._maintenance is not None:
            self._maintenance.cancel()
            await asyncio.gather(self._maintenance, return_exceptions=True)
            self._maintenance = None
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def wait_for_maintenance(self) -> None:
        """Wait until older rows are searchable by keyword and the index is built."""
        if self._maintenance is not None:
            await asyncio.shield(self._maintenance)

    async def _configure(self, conn: AsyncConnection[Any]) -> None:
        await register_vector_async(conn)
        # ACL filters are applied after the HNSW scan. Raising ef_search, and on
        # pgvector >= 0.8 iterative scans, keeps filtered queries from returning
        # fewer than top_k rows when many neighbours are not visible to the caller.
        await conn.execute(sql.SQL("SET hnsw.ef_search = {}").format(sql.Literal(self.ef_search)))
        if self._iterative_scan:
            await conn.execute("SET hnsw.iterative_scan = relaxed_order")
        await conn.commit()

    def _tsv_expr(self, metadata: sql.Composable, content: sql.Composable) -> sql.Composed:
        return sql.SQL(_TSV_EXPR).format(
            cfg=sql.Literal(self.text_search_config), metadata=metadata, content=content
        )

    async def _ensure_schema(self) -> None:
        dim = self.embedder.dimensions
        t = self.table
        async with await AsyncConnection.connect(self.dsn, autocommit=True) as conn:
            # Never queue behind long-running queries holding the table: fail fast instead.
            await conn.execute(
                sql.SQL("SET lock_timeout = {}").format(sql.Literal(self.lock_timeout))
            )
            await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            row = await (
                await conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).fetchone()
            version = tuple(int(p) for p in row[0].split(".")[:2]) if row else (0, 0)
            self._iterative_scan = version >= (0, 8)

            # Canonical name: "English" and "pg_catalog.english" are both 'english'.
            # Also fails fast on configs that don't exist.
            canonical_row = await (
                await conn.execute("SELECT %s::regconfig::text", (self.text_search_config,))
            ).fetchone()
            assert canonical_row is not None
            canonical = canonical_row[0]

            # quote_ident: the table is created with a quoted identifier, so mixed-case
            # names must be looked up quoted too.
            columns = {
                r[0]: r[1:]
                for r in await (
                    await conn.execute(
                        "SELECT attname, atttypmod, attgenerated, "
                        "col_description(attrelid, attnum) FROM pg_attribute "
                        "WHERE attrelid = to_regclass(quote_ident(%s)) "
                        "AND attname IN ('embedding', 'tsv') AND NOT attisdropped",
                        (t,),
                    )
                ).fetchall()
            }
            if "embedding" in columns and columns["embedding"][0] != dim:
                raise ValueError(
                    f"Table {t} stores {columns['embedding'][0]}-dimension embeddings but the "
                    f"configured embedder produces {dim}. Use a different table or re-index."
                )
            if "tsv" in columns:
                _, generated, comment = columns["tsv"]
                if generated:
                    raise ValueError(
                        f"Table {t} has a generated tsv column from a pre-release build. Run: "
                        f'ALTER TABLE "{t}" ALTER COLUMN tsv DROP EXPRESSION'
                    )
                stored = (comment or "").removeprefix(_CONFIG_MARKER) or None
                if stored is not None and stored != canonical:
                    raise ValueError(
                        f"Table {t} was built with text search config '{stored}', not "
                        f"'{canonical}'. Use a different table or re-index."
                    )

            async with conn.transaction():
                await conn.execute(
                    sql.SQL(_SCHEMA).format(
                        table=sql.Identifier(t),
                        dim=sql.Literal(dim),
                        doc_idx=sql.Identifier(f"{t}_document_id_idx"),
                        users_idx=sql.Identifier(f"{t}_acl_users_idx"),
                        groups_idx=sql.Identifier(f"{t}_acl_groups_idx"),
                        hnsw_idx=sql.Identifier(f"{t}_embedding_hnsw_idx"),
                    )
                )
                await conn.execute(
                    sql.SQL("COMMENT ON COLUMN {}.tsv IS {}").format(
                        sql.Identifier(t), sql.Literal(_CONFIG_MARKER + canonical)
                    )
                )

    async def _maintain_fulltext(self) -> None:
        """Fill in tsv for rows written before full-text search existed, in small
        batches, then build the full-text index without blocking writes."""
        t = sql.Identifier(self.table)
        idx_name = f"{self.table}_tsv_idx"
        try:
            backfill = sql.SQL(
                "UPDATE {t} SET tsv = {expr} WHERE id IN "
                "(SELECT id FROM {t} WHERE tsv IS NULL LIMIT %s FOR UPDATE SKIP LOCKED)"
            ).format(
                t=t, expr=self._tsv_expr(sql.Identifier("metadata"), sql.Identifier("content"))
            )
            total = 0
            while True:
                async with self.pool.connection() as conn:
                    cur = await conn.execute(backfill, (self.backfill_batch_size,))
                if cur.rowcount <= 0:
                    break
                total += cur.rowcount
            if total:
                log.info("full-text backfill of %s: %d rows", self.table, total)

            # CREATE INDEX CONCURRENTLY can't run in a transaction, so use an autocommit
            # connection. A previous interrupted build leaves an INVALID index: rebuild it.
            async with await AsyncConnection.connect(self.dsn, autocommit=True) as conn:
                row = await (
                    await conn.execute(
                        "SELECT indisvalid FROM pg_index "
                        "WHERE indexrelid = to_regclass(quote_ident(%s))",
                        (idx_name,),
                    )
                ).fetchone()
                if row and not row[0]:
                    await conn.execute(
                        sql.SQL("DROP INDEX CONCURRENTLY {}").format(sql.Identifier(idx_name))
                    )
                if not row or not row[0]:
                    await conn.execute(
                        sql.SQL(
                            "CREATE INDEX CONCURRENTLY IF NOT EXISTS {} ON {} USING gin (tsv)"
                        ).format(sql.Identifier(idx_name), t)
                    )
                    log.info("built full-text index %s", idx_name)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("full-text maintenance of %s failed; retried on next start", self.table)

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
                                 entities, acl_public, acl_users, acl_groups, embedding, tsv)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, {tsv})
            ON CONFLICT (id) DO UPDATE SET
                document_id = EXCLUDED.document_id, position = EXCLUDED.position,
                parent_id = EXCLUDED.parent_id, content = EXCLUDED.content,
                metadata = EXCLUDED.metadata, entities = EXCLUDED.entities,
                acl_public = EXCLUDED.acl_public, acl_users = EXCLUDED.acl_users,
                acl_groups = EXCLUDED.acl_groups, embedding = EXCLUDED.embedding,
                tsv = EXCLUDED.tsv, updated_at = now()
            """
        ).format(
            table=sql.Identifier(self.table),
            tsv=self._tsv_expr(sql.SQL("%s::jsonb"), sql.SQL("%s")),
        )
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
                Jsonb(c.metadata),  # inputs to the tsv expression
                c.content,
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
