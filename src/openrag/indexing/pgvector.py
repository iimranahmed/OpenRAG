"""PostgreSQL + pgvector chunk store, with Postgres full-text search on the same table.

Each chunk is one row holding its text, metadata, ACL, embedding and a `tsvector`.
Vector search (``search``) and keyword search (``search_keyword``, or the
``keyword_searcher()`` adapter) read the same rows, so a chunk is written once.
Permissions are enforced in the SQL WHERE clause, so rows the caller cannot see are never
returned.

`tsv` is computed by a BEFORE INSERT OR UPDATE trigger, so it always matches `content`
and `metadata`, whatever code writes the row.

Schema handling is deliberately simple: ``open()`` creates a missing table with all its
indexes, and on an existing table only reads the catalog to check it matches the
configuration. There is no in-place upgrade: a table that doesn't match (for example one
created before full-text search existed) is reported with instructions to drop it and
re-sync, which is safe because syncing is idempotent.

Requires the `postgres` extra: pip install "openrag[postgres]".
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

from openrag.core.interfaces import Embedder, SyncInProgress, SyncInterrupted, SyncState
from openrag.core.models import ACL, Chunk, Principal, ScoredChunk

try:
    import numpy as np
    from pgvector.psycopg import register_vector_async
    from psycopg import AsyncConnection, InterfaceError, OperationalError, sql
    from psycopg.types.json import Jsonb
    from psycopg_pool import AsyncConnectionPool
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        'PgVectorStore needs the postgres extra: pip install "openrag[postgres]"'
    ) from exc

log = logging.getLogger(__name__)

# Default stemming language for the tsv trigger when full-text search is not configured.
_DEFAULT_TEXT_SEARCH_CONFIG = "english"

_CREATE_TABLE = """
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
CREATE INDEX IF NOT EXISTS {doc_idx} ON {table} (document_id);
CREATE INDEX IF NOT EXISTS {hnsw_idx} ON {table} USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS {tsv_idx} ON {table} USING gin (tsv);
CREATE OR REPLACE FUNCTION {fn}() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    NEW.tsv := {expr};
    RETURN NEW;
END
$fn$;
CREATE TRIGGER {trg} BEFORE INSERT OR UPDATE ON {table}
    FOR EACH ROW EXECUTE FUNCTION {fn}();
COMMENT ON COLUMN {table}.tsv IS {marker};
COMMENT ON COLUMN {table}.embedding IS {model_marker};
"""

# Heading breadcrumb weighted above body text, computed from the trigger's NEW row.
_TSV_EXPR = (
    "setweight(to_tsvector({cfg}::regconfig, coalesce(NEW.metadata->>'breadcrumb', '')), 'A')"
    " || setweight(to_tsvector({cfg}::regconfig, NEW.content), 'B')"
)

# The text search config a table's tsv values are built with is recorded as a comment
# on the column, so a later config change is detected instead of silently mixing stemmers.
_CONFIG_MARKER = "openrag:text_search_config="
# Which embedder built the vectors (spec 005, #22): checked on open so a model change of
# the same size is caught instead of mixing incompatible vectors.
_MODEL_MARKER = "openrag:embedder="

# Where each source's last successful sync stopped (spec 006). Created and reset together
# with the chunk table: rebuilding the index must also forget every position (R2).
_CREATE_SYNC_STATE = """
CREATE TABLE {state} (
    source    text PRIMARY KEY,
    cursor    text,
    synced_at timestamptz NOT NULL DEFAULT now(),
    documents integer NOT NULL DEFAULT 0 CHECK (documents >= 0),
    chunks    integer NOT NULL DEFAULT 0 CHECK (chunks >= 0),
    skipped   integer NOT NULL DEFAULT 0 CHECK (skipped >= 0),
    settings  text
)
"""

# Quote one lexeme for tsquery input, where backslash and single quote are the escapes:
# chr(39) is ' and chr(92) is \\. (quote_literal is wrong here: for text containing a
# backslash it emits E'...' syntax, which tsquery does not understand.)
_TSQUERY_LEXEME = (
    "chr(39) || replace(replace(lexeme, chr(92), chr(92) || chr(92)),"
    " chr(39), chr(39) || chr(39)) || chr(39)"
)

_ACL_CLAUSE = """(acl_public
       OR %(user)s = ANY (acl_users)
       OR acl_groups && %(groups)s::text[])"""
# Optional source filter, in the query like permissions (review of #31): document ids are
# "<source>:<path>". With no filter, %(sources)s is NULL and the clause is true.
_SOURCE_CLAUSE = """(%(sources)s::text[] IS NULL
       OR EXISTS (SELECT 1 FROM unnest(%(sources)s::text[]) AS s
                  WHERE starts_with(document_id, s || ':')))"""

_COLUMNS = """id, document_id, position, parent_id, content, metadata, entities,
       acl_public, acl_users, acl_groups"""


# Postgres truncates identifiers to 63 bytes. The longest derived name is
# "<table>_embedding_hnsw_idx" (20 extra bytes), so a 40-byte limit keeps every derived
# trigger/index name intact. All names are quoted, so any characters are fine.
# Keyword search candidates (spec 015, #15). Scoring every row that shares a common
# word with the question made search time grow with the table, so candidates come in
# tiers, each used only while the earlier ones give fewer than top_k rows:
#   1. rows with a rare question word (through the GIN index, all of them);
#   2. rows with every common question word;
#   3. rows with the two least frequent common words (questions with three or more);
#   4. rows with any common word.
# Tiers 2-4 stop after _KEYWORD_POOL visible rows (or top_k, if larger), each through the
# index or by a capped scan depending on how common its words are (_capped_tier). A
# caller who can see no more than _KEYWORD_POOL rows in all skips the tiers: those rows
# are matched directly, in one pass. Rows with
# a rare word rank first, so chunks matching only common words cannot crowd them out
# (FR-003); within that, candidates are ranked with all the question words, as before.
# A word is common when the planner statistics for the tsv column
# (pg_stats.most_common_elems, kept up to date by ANALYZE) say at least
# _COMMON_LEXEME_FREQUENCY of rows contain it; without statistics every word is rare and
# search behaves exactly as before. Values chosen by the benchmark in
# benchmarks/keyword_search.py (research R3/R4 of spec 015).
_COMMON_LEXEME_FREQUENCY = 0.01
_KEYWORD_POOL = 250

_INDEX_SHARE = 0.5


def _capped_tier(name: str, query: str, share: str, gate: str) -> str:
    """One capped tier, as two branches of which exactly one runs: through the GIN index
    when the words' posting lists are short (their frequencies add up to at most
    _INDEX_SHARE of the rows), else a scan that checks permissions first and stops at the
    cap. ts_match_vq is the function behind @@; called directly it is not indexable, so
    the planner cannot read a very common word's whole posting list before the LIMIT."""
    return f"""
{name} AS MATERIALIZED (
    (SELECT id FROM {{table}}, q
     WHERE {gate} AND q.{query} IS NOT NULL AND q.{share} <= {{index_share}}
       AND tsv @@ q.{query} AND {{acl}} AND {{src}}
     LIMIT greatest({{pool}}, %(k)s))
    UNION ALL
    (SELECT id FROM {{table}}, q
     WHERE {gate} AND q.{query} IS NOT NULL AND q.{share} > {{index_share}}
       AND CASE WHEN {{acl}} AND {{src}} THEN ts_match_vq(tsv, q.{query}) ELSE false END
     LIMIT greatest({{pool}}, %(k)s))
),"""


_KEYWORD_SEARCH = (
    """
WITH stats AS (
    SELECT u.e, u.f
    FROM pg_stats s,
         unnest(s.most_common_elems::text::text[], s.most_common_elem_freqs) AS u(e, f)
    WHERE s.attname = 'tsv' AND s.tablename = {tname}
      AND s.schemaname = (SELECT n.nspname FROM pg_class c
                          JOIN pg_namespace n ON n.oid = c.relnamespace
                          WHERE c.oid = to_regclass(quote_ident({tname})))
),
lx AS (
    SELECT lexeme, coalesce((SELECT max(f) FROM stats WHERE e = lexeme), 0) AS freq
    FROM unnest(tsvector_to_array(to_tsvector({cfg}::regconfig, %(text)s))) AS lexeme
),
cw AS (SELECT lexeme, freq FROM lx WHERE freq >= {common}),
cw2 AS (SELECT lexeme, freq FROM cw ORDER BY freq, lexeme LIMIT 2),
q AS (
    SELECT
        nullif(array_to_string(array(SELECT {lex} FROM lx), ' | '), '')::tsquery AS rank_q,
        nullif(array_to_string(array(SELECT {lex} FROM lx WHERE freq < {common}), ' | '),
               '')::tsquery AS rare_q,
        nullif(array_to_string(array(SELECT {lex} FROM cw), ' & '), '')::tsquery AS all_q,
        nullif(array_to_string(array(SELECT {lex} FROM cw), ' | '), '')::tsquery AS any_q,
        CASE WHEN (SELECT count(*) FROM cw) >= 3 THEN
            nullif(array_to_string(array(SELECT {lex} FROM cw2), ' & '), '')::tsquery
        END AS pair_q,
        (SELECT coalesce(sum(freq), 0) FROM cw) AS cw_share,
        (SELECT coalesce(sum(freq), 0) FROM cw2) AS pair_share,
        -- Rows expected to hold every common word, if the words were independent.
        (SELECT greatest(reltuples, 0) FROM pg_class
         WHERE oid = to_regclass(quote_ident({tname})))
            * (SELECT exp(sum(ln(freq))) FROM cw) AS all_rows
),
-- Callers who can see few rows (narrow access, a small source): read at most one more
-- visible row than the pool. If that is all there is, match within it and skip the
-- tiers, which would each have to read the whole table to fill their cap.
visible AS MATERIALIZED (
    SELECT id, tsv FROM {table}
    WHERE {acl} AND {src}
    LIMIT greatest({pool}, %(k)s) + 1
),
few AS (SELECT count(*) <= greatest({pool}, %(k)s) AS yes FROM visible),
small AS MATERIALIZED (
    SELECT id, CASE WHEN q.rare_q IS NOT NULL AND tsv @@ q.rare_q THEN 0 ELSE 1 END AS tier
    FROM visible, q
    WHERE (SELECT yes FROM few) AND q.rank_q IS NOT NULL AND tsv @@ q.rank_q
),
rare AS MATERIALIZED (
    SELECT id FROM {table}, q
    WHERE NOT (SELECT yes FROM few)
      AND q.rare_q IS NOT NULL AND tsv @@ q.rare_q AND {acl} AND {src}
),"""
    # A scan for every common word that is expected to find far fewer than top_k rows
    # would read the whole table for nothing (long questions); the later tiers cover it.
    + _capped_tier(
        "every",
        "all_q",
        "cw_share",
        "NOT (SELECT yes FROM few) AND (SELECT count(*) FROM rare) < %(k)s"
        " AND (q.cw_share <= {index_share} OR q.all_rows >= %(k)s / 4.0)",
    )
    + _capped_tier(
        "pair",
        "pair_q",
        "pair_share",
        "NOT (SELECT yes FROM few)"
        " AND (SELECT count(*) FROM (SELECT id FROM rare UNION SELECT id FROM every) AS u)"
        " < %(k)s",
    )
    + _capped_tier(
        "fill",
        "any_q",
        "cw_share",
        "NOT (SELECT yes FROM few) AND (SELECT count(*) FROM (SELECT id FROM rare"
        " UNION SELECT id FROM every UNION SELECT id FROM pair) AS u) < %(k)s",
    )
    + """
candidates AS (
    SELECT id, min(tier) AS tier FROM (
        SELECT id, tier FROM small
        UNION ALL SELECT id, 0 AS tier FROM rare
        UNION ALL SELECT id, 1 FROM every
        UNION ALL SELECT id, 1 FROM pair
        UNION ALL SELECT id, 1 FROM fill
    ) AS c GROUP BY id
)
SELECT """
    + _COLUMNS
    + """, ts_rank(tsv, q.rank_q, 1) AS score
FROM {table} JOIN candidates USING (id), q
ORDER BY candidates.tier, score DESC, id
LIMIT %(k)s
"""
)

_MAX_TABLE_NAME_BYTES = 40


class SchemaMismatchError(ValueError):
    """The existing table doesn't match the configuration and must be rebuilt."""


class PgVectorStore:
    """Chunk store backed by a pgvector table with an HNSW cosine index.

    Call ``open()`` before use and ``close()`` when done (the API does this on startup
    and shutdown).

    ``text_search_config`` is the Postgres stemming language used to build the full-text
    column (e.g. ``english``, ``simple``); new tables always get it. ``keyword_search``
    says whether keyword search is used: when False, an existing table is not checked
    for full-text support and ``search_keyword`` is unavailable, but turning keyword
    search on later with the same language needs no rebuild.
    """

    def __init__(
        self,
        dsn: str,
        embedder: Embedder,
        table: str = "openrag_chunks",
        min_pool_size: int = 1,
        max_pool_size: int = 10,
        ef_search: int = 100,
        text_search_config: str = _DEFAULT_TEXT_SEARCH_CONFIG,
        keyword_search: bool = True,
    ) -> None:
        if not table or len(table.encode()) > _MAX_TABLE_NAME_BYTES:
            raise ValueError(
                f"Invalid table name {table!r}: it must be 1 to {_MAX_TABLE_NAME_BYTES} bytes "
                "long, so the trigger and index names derived from it fit Postgres' limit."
            )
        self.dsn = dsn
        self.text_search_config = text_search_config
        self.keyword_search = keyword_search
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

    def _rebuild_hint(self) -> str:
        return (
            f'To rebuild it, drop the table (DROP TABLE "{self.table}") and sync your '
            "sources again, or set a different vector_store.table."
        )

    async def _ensure_schema(self) -> None:
        """Create the table if it's missing; otherwise check it matches the config.

        On an existing chunk table this only reads the catalog and never changes it. The
        one exception to "no DDL" is the sync-state table, which is created if it is
        missing (spec 006): it holds only sync positions, so creating it never touches
        indexed data.
        """
        dim = self.embedder.dimensions
        t = self.table
        async with await AsyncConnection.connect(self.dsn, autocommit=True) as conn:
            await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            row = await (
                await conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).fetchone()
            version = tuple(int(p) for p in row[0].split(".")[:2]) if row else (0, 0)
            self._iterative_scan = version >= (0, 8)

            # Canonical name: "English" and "pg_catalog.english" are both 'english'.
            # Also fails fast on configs that don't exist.
            canonical_row = await (
                await conn.execute(
                    "SELECT %s::regconfig::text",
                    (self.text_search_config,),
                )
            ).fetchone()
            assert canonical_row is not None
            canonical = canonical_row[0]

            async with conn.transaction():
                # Serialises table creation between instances starting at the same time.
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext(%s))", (f"openrag:schema:{t}",)
                )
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
                state = sql.Identifier(self.state_table)
                if not columns:
                    # A new index starts with no sync positions, even if a state table
                    # outlived a dropped chunk table (spec 006 R2).
                    await conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(state))
                    await conn.execute(sql.SQL(_CREATE_SYNC_STATE).format(state=state))
                    await conn.execute(
                        sql.SQL(_CREATE_TABLE).format(
                            table=sql.Identifier(t),
                            dim=sql.Literal(dim),
                            doc_idx=sql.Identifier(f"{t}_document_id_idx"),
                            hnsw_idx=sql.Identifier(f"{t}_embedding_hnsw_idx"),
                            tsv_idx=sql.Identifier(f"{t}_tsv_idx"),
                            fn=sql.Identifier(f"{t}_tsv"),
                            trg=sql.Identifier(f"{t}_tsv"),
                            expr=sql.SQL(_TSV_EXPR).format(cfg=sql.Literal(canonical)),
                            marker=sql.Literal(_CONFIG_MARKER + canonical),
                            model_marker=sql.Literal(_MODEL_MARKER + self.embedder.identity),
                        )
                    )
                    return
                # Existing index without a state table (created before spec 006, or the
                # state table was dropped): create it; missing state means a full sync.
                found = await (
                    await conn.execute("SELECT to_regclass(quote_ident(%s))", (self.state_table,))
                ).fetchone()
                if found is None or found[0] is None:
                    await conn.execute(sql.SQL(_CREATE_SYNC_STATE).format(state=state))

            await self._check_existing_table(conn, columns, dim, canonical)

    async def _check_existing_table(
        self,
        conn: AsyncConnection[Any],
        columns: dict[str, tuple[Any, ...]],
        dim: int,
        canonical: str,
    ) -> None:
        t = self.table
        if "embedding" in columns:
            stored_dim, _, comment = columns["embedding"]
            problems = []
            if stored_dim != dim:
                problems.append(
                    f"stores {stored_dim}-dimension embeddings but the configured embedder "
                    f"produces {dim}"
                )
            if comment and comment.startswith(_MODEL_MARKER):
                built_with = comment.removeprefix(_MODEL_MARKER)
                if built_with != self.embedder.identity:
                    problems.append(
                        f"was built with embedding model '{built_with}', but the configured "
                        f"embedder is '{self.embedder.identity}'"
                    )
            elif not problems and comment:
                # Someone replaced OpenRAG's record (review of #35): say so, rather than
                # calling it an old table. Startup still writes nothing.
                log.warning(
                    "Table %s: the embedding column's comment (%r) isn't OpenRAG's model "
                    "record; it may have been overwritten, so a model change can't be "
                    "detected. Rebuild the table (drop it and sync again) to restore the "
                    "check, and leave that comment as OpenRAG writes it.",
                    t,
                    comment[:80],
                )
            elif not problems:
                # Created before the model was recorded (spec 005, clarified B): don't
                # write anything at startup; just say the check isn't possible yet.
                log.warning(
                    "Table %s was created before OpenRAG recorded the embedding model, so a "
                    "model change can't be detected. Rebuild it (drop the table and sync "
                    "again) to enable the check.",
                    t,
                )
            if problems:
                raise SchemaMismatchError(
                    f"Table {t} {' and '.join(problems)}. {self._rebuild_hint()}"
                )

        if self.keyword_search:
            if "tsv" not in columns:
                raise SchemaMismatchError(
                    f"Table {t} was created before full-text search existed, so keyword "
                    f"search can't use it. {self._rebuild_hint()}"
                )
            _, generated, comment = columns["tsv"]
            has_trigger = await (
                await conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = "
                    "to_regclass(quote_ident(%s)) AND tgname = %s AND NOT tgisinternal)",
                    (t, f"{t}_tsv"),
                )
            ).fetchone()
            if generated or not has_trigger or not has_trigger[0]:
                raise SchemaMismatchError(
                    f"Table {t} was created by a pre-release build of full-text search. "
                    f"{self._rebuild_hint()}"
                )
            stored = (comment or "").removeprefix(_CONFIG_MARKER)
            if stored != canonical:
                raise SchemaMismatchError(
                    f"Table {t} was built with text search config '{stored}', not "
                    f"'{canonical}'. {self._rebuild_hint()}"
                )

        # Indexes are only created with the table. If one has since gone missing (or a
        # build failed), say how to rebuild it without blocking writes, rather than
        # building it during startup.
        # The ACL GIN indexes are deliberately not created: the permission predicate is
        # never index-driven in this query shape, so they only cost writes (spec 007, #26).
        expected = [
            f"{t}_document_id_idx",
            f"{t}_embedding_hnsw_idx",
        ] + ([f"{t}_tsv_idx"] if "tsv" in columns else [])
        present = {
            r[0]: r[1]
            for r in await (
                await conn.execute(
                    "SELECT c.relname, i.indisvalid FROM pg_index i "
                    "JOIN pg_class c ON c.oid = i.indexrelid "
                    "WHERE i.indrelid = to_regclass(quote_ident(%s))",
                    (t,),
                )
            ).fetchall()
        }
        for name in expected:
            if not present.get(name):
                log.warning(
                    "Index %s on table %s is %s; searches will be slow until it is rebuilt, "
                    "e.g. with REINDEX INDEX CONCURRENTLY or by recreating the table.",
                    name,
                    t,
                    "invalid" if name in present else "missing",
                )

    @property
    def state_table(self) -> str:
        return f"{self.table}_sync_state"

    def sync_state(self) -> PgSyncState:
        return PgSyncState(self)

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
        ).format(table=sql.Identifier(self.table))  # tsv is set by the trigger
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

    async def document_chunks(self, document_id: str, principal: Principal) -> list[Chunk]:
        """Chunks of one document the principal may see, ordered by position (spec 013)."""
        stmt = sql.SQL(
            "SELECT "
            + _COLUMNS
            + " FROM {table} WHERE document_id = %(doc)s AND "
            + _ACL_CLAUSE
            + " ORDER BY position, id"
        ).format(table=sql.Identifier(self.table))
        params = {
            "doc": document_id,
            "user": principal.user_id,
            "groups": sorted(principal.groups),
        }
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(stmt, params)).fetchall()
        return [
            Chunk(
                id=r[0],
                document_id=r[1],
                position=r[2],
                parent_id=r[3],
                content=r[4],
                metadata=r[5],
                entities=r[6],
                acl=ACL(public=r[7], users=set(r[8]), groups=set(r[9])),
            )
            for r in rows
        ]

    async def delete_document(self, document_id: str) -> None:
        query = sql.SQL("DELETE FROM {table} WHERE document_id = %s").format(
            table=sql.Identifier(self.table)
        )
        async with self.pool.connection() as conn:
            await conn.execute(query, (document_id,))

    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        """Vector (cosine) search."""
        [q] = await self.embedder.embed([query])
        stmt = sql.SQL(
            "SELECT " + _COLUMNS + ", 1 - (embedding <=> %(q)s) AS score "
            "FROM {table} WHERE " + _ACL_CLAUSE + " AND " + _SOURCE_CLAUSE + " "
            "ORDER BY embedding <=> %(q)s LIMIT %(k)s"
        ).format(table=sql.Identifier(self.table))
        return await self._fetch(stmt, {"q": _vector(q)}, principal, top_k, "pgvector", sources)

    async def search_keyword(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        """Full-text search. Any query word may match (OR), so natural-language questions
        work; chunks matching more words, or matching in their heading, rank higher.

        Only a bounded set of candidates is ranked (see ``_KEYWORD_SEARCH``): rows with a
        rare question word first, then rows with all the common words, then rows with any
        word, so a common word no longer makes search read the whole table. The caller
        still gets ``min(top_k, visible matches)`` results."""
        if not self.keyword_search:
            raise RuntimeError("Keyword search is disabled for this store (keyword_search=False)")
        return await self._fetch(
            self.keyword_statement(), {"text": query}, principal, top_k, "pg_fts", sources
        )

    def keyword_statement(self) -> sql.Composed:
        """The keyword search statement (parameters: text, user, groups, sources, k), for
        ``search_keyword`` and for EXPLAIN in the benchmark."""
        return sql.SQL(_KEYWORD_SEARCH).format(
            table=sql.Identifier(self.table),
            tname=sql.Literal(self.table),
            cfg=sql.Literal(self.text_search_config),
            lex=sql.SQL(_TSQUERY_LEXEME),
            acl=sql.SQL(_ACL_CLAUSE),
            src=sql.SQL(_SOURCE_CLAUSE),
            common=sql.Literal(_COMMON_LEXEME_FREQUENCY),
            pool=sql.Literal(_KEYWORD_POOL),
            index_share=sql.Literal(_INDEX_SHARE),
        )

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
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        params = {
            **params,
            "sources": list(sources) if sources else None,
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


class PgSyncState:
    """Sync state in ``<table>_sync_state``, shared by every instance using the index.

    ``lock`` holds a session advisory lock on its own connection, outside the pool, for
    the whole sync: a crashed instance never leaves a source locked (spec 006 R4), and
    many syncs at once can't use up the pool searches need (review of #36).
    """

    def __init__(self, store: PgVectorStore) -> None:
        self.store = store
        self._select = sql.SQL(
            "SELECT source, cursor, documents, chunks, skipped, synced_at, settings FROM {}"
        ).format(sql.Identifier(store.state_table))

    @staticmethod
    def _row(r: Sequence[Any]) -> SyncState:
        return SyncState(
            source=r[0],
            cursor=r[1],
            documents=r[2],
            chunks=r[3],
            skipped=r[4],
            synced_at=r[5],
            settings=r[6],
        )

    async def get(self, source: str) -> SyncState | None:
        async with self.store.pool.connection() as conn:
            row = await (
                await conn.execute(self._select + sql.SQL(" WHERE source = %s"), (source,))
            ).fetchone()
        return self._row(row) if row else None

    async def all(self) -> dict[str, SyncState]:
        async with self.store.pool.connection() as conn:
            rows = await (await conn.execute(self._select)).fetchall()
        return {r[0]: self._row(r) for r in rows}

    @asynccontextmanager
    async def lock(self, source: str) -> AsyncIterator[_PgLease]:
        t = self.store.table
        conn = await AsyncConnection.connect(self.store.dsn, autocommit=True)
        try:
            # Two 32-bit keys (table, source): keeps different sources from sharing a key.
            # Also note which chunk table this sync writes to (review of #36, item 4).
            row = await (
                await conn.execute(
                    "SELECT pg_try_advisory_lock(hashtext(%s), hashtext(%s)), "
                    "to_regclass(quote_ident(%s))::oid",
                    (t, source, t),
                )
            ).fetchone()
            if not (row and row[0]):
                raise SyncInProgress(source)
            yield _PgLease(self, conn, source, row[1])
        finally:
            await conn.close()  # ends the session, which releases the lock


class _PgLease:
    def __init__(
        self, states: PgSyncState, conn: AsyncConnection[Any], source: str, table_oid: Any
    ) -> None:
        self._states, self._conn, self._source, self._oid = states, conn, source, table_oid

    async def save(self, state: SyncState) -> SyncState:
        """Save on the lock's own connection: if the lock was lost, so is the save."""
        store = self._states.store
        query = sql.SQL(
            "INSERT INTO {t} (source, cursor, documents, chunks, skipped, settings, synced_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, now()) ON CONFLICT (source) DO UPDATE SET "
            "cursor = EXCLUDED.cursor, documents = EXCLUDED.documents, "
            "chunks = EXCLUDED.chunks, skipped = EXCLUDED.skipped, "
            "settings = EXCLUDED.settings, synced_at = now() "
            "RETURNING source, cursor, documents, chunks, skipped, synced_at, settings"
        ).format(t=sql.Identifier(store.state_table))
        params = (
            state.source,
            state.cursor,
            state.documents,
            state.chunks,
            state.skipped,
            state.settings,
        )
        try:
            async with self._conn.transaction():
                # The lock startup takes to create or check the tables: the index can't
                # be rebuilt between this check and the write.
                await self._conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext(%s))",
                    (f"openrag:schema:{store.table}",),
                )
                now = await (
                    await self._conn.execute(
                        "SELECT to_regclass(quote_ident(%s))::oid", (store.table,)
                    )
                ).fetchone()
                if self._oid is None or now is None or now[0] != self._oid:
                    raise SyncInterrupted(
                        f"The index table '{store.table}' was rebuilt while source "
                        f"'{self._source}' was syncing, so its sync position was not saved. "
                        "Sync the source again."
                    )
                row = await (await self._conn.execute(query, params)).fetchone()
        except (OperationalError, InterfaceError) as exc:  # connection lost or closed
            raise SyncInterrupted(
                f"Lost the database connection holding the sync lock for source "
                f"'{self._source}', so its sync position was not saved. Sync the source again."
            ) from exc
        assert row is not None
        return PgSyncState._row(row)


class PgKeywordSearcher:
    """Searcher view over a PgVectorStore's full-text index. Writes go through the store."""

    def __init__(self, store: PgVectorStore) -> None:
        self.store = store

    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]:
        return await self.store.search_keyword(query, principal, top_k, sources)


def _vector(values: Sequence[float]) -> Any:
    return np.asarray(values, dtype=np.float32)
