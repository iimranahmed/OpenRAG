"""Keyword search benchmark (spec 015, issue #15).

Builds a generated corpus of a chosen size in a throwaway table created by the real
``PgVectorStore`` (same schema and ``tsv`` trigger), then times
``PgVectorStore.search_keyword`` per question kind and reports latency, result counts,
hidden rows returned and relevance. ``--baseline`` times the pre-015 statement instead,
on the same corpus, for "before" figures.

    OPENRAG_BENCH_PG_URL=postgresql://postgres:test@localhost:55432/postgres \\
        python -m benchmarks.keyword_search --chunks 100000

It never reads the application config: without OPENRAG_BENCH_PG_URL it refuses to run,
so it cannot touch a real index. Its table is dropped at exit (also on Ctrl-C) unless
``--keep``.
"""

from __future__ import annotations

import argparse
import asyncio
import bisect
import itertools
import json
import os
import random
import statistics
import sys
import time
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from typing import Any

ENV_URL = "OPENRAG_BENCH_PG_URL"
TOP_K = 50

# Everyday and technical words, most common first (ranks drive the Zipf-like skew).
# One word per stem, so stemming does not merge two ranks.
_HEAD_TEXT = """
service configure user request data error system update version file time team project
issue change report access server client account payment test build release network
policy process message value support new document query page log cache database queue
event job task deploy config limit retry timeout backup storage memory disk metric alert
incident customer order invoice ledger price product search index schema table column
field record batch stream worker thread session token password login role group permit
audit review approve design spec plan goal meet note email call chat ticket sprint board
"""
HEAD_WORDS = _HEAD_TEXT.split()

# Lexeme tail generated from syllables: letters only, so it never collides with the
# planted terms (which contain digits).
_SYLLABLES = [c + v for c in "bdfgklmnprstvz" for v in "aeiou"]
TAIL_SIZE = 20_000
ZIPF_EXPONENT = 1.07
WORDS_PER_CHUNK = 50
PLANTED_TERMS = 6
PLANTED_PER_TERM = 20


@dataclass(frozen=True)
class User:
    user: str
    groups: tuple[str, ...]


USERS = {
    "broad": User("ana", ("g0", "g1", "g2", "g3", "g4")),
    "narrow": User("nora", ("narrow",)),
    "nobody": User("zed", ()),
}

KINDS = (
    "common",
    "single_common",
    "mixed_rare",
    "rare",
    "long",
    "narrow_user",
    "no_access",
    "tiny_source",
    "no_terms",
)


@dataclass(frozen=True)
class Row:
    id: str
    document_id: str
    content: str
    breadcrumb: str
    public: bool
    users: tuple[str, ...]
    groups: tuple[str, ...]


@dataclass(frozen=True)
class Question:
    kind: str
    text: str
    who: str
    sources: tuple[str, ...] | None = None
    planted: tuple[str, ...] = ()


def vocabulary() -> list[str]:
    tail = ("".join(p) for p in itertools.product(_SYLLABLES, repeat=3))
    return HEAD_WORDS + list(itertools.islice(tail, TAIL_SIZE))


def planted(n: int) -> dict[str, tuple[str, ...]]:
    """Rare terms and the rows that contain them (the known-relevant chunks)."""
    count = max(1, min(PLANTED_PER_TERM, n // 100))
    stride = n // count
    return {
        f"xq{k:03d}": tuple(f"c{(k * 977 + 31 + j * stride) % n}" for j in range(count))
        for k in range(PLANTED_TERMS)
    }


def _source(i: int) -> str:
    x = i % 100
    if x == 0:
        return "tiny"
    if x < 15:
        return "jira"
    return "code" if x < 40 else "docs"


def generate_rows(n: int, seed: int) -> Iterator[Row]:
    rng = random.Random(seed)
    words = vocabulary()
    cum = list(itertools.accumulate(1 / (r + 1) ** ZIPF_EXPONENT for r in range(len(words))))
    total = cum[-1]
    plant: dict[int, list[str]] = {}
    for term, ids in planted(n).items():
        for rid in ids:
            plant.setdefault(int(rid[1:]), []).append(term)
    heads = HEAD_WORDS[5:60]
    for i in range(n):
        src = _source(i)
        doc = i // 8
        drawn = [words[bisect.bisect(cum, rng.random() * total)] for _ in range(WORDS_PER_CHUNK)]
        terms = plant.get(i, [])
        if terms:
            drawn[: len(terms)] = terms
        hr = random.Random(seed * 1_000_003 + doc)
        breadcrumb = " > ".join(hr.sample(heads, 3))
        public = src != "jira" and i % 200 == 7
        groups: tuple[str, ...] = ("narrow",) if i % 100 == 50 else (f"g{i % 10}",)
        if terms:  # planted rows are visible to the broad user, so recall can be measured
            public, groups = False, ("g0",)
        yield Row(
            id=f"c{i}",
            document_id=f"{src}:doc{doc}",
            content=" ".join(drawn),
            breadcrumb=breadcrumb,
            public=public,
            users=(f"u{i % 1000}",),
            groups=groups,
        )


def questions(n: int, seed: int) -> list[Question]:
    """The fixed question set. ``seed`` is accepted for symmetry; the set depends on n."""
    del seed
    p = list(planted(n))
    common = "How do I configure the service for a new user?"
    return [
        Question("common", common, "broad"),
        Question("common", "Why did the payment request return an error?", "broad"),
        Question("single_common", "service", "broad"),
        Question("mixed_rare", f"Why does the service fail with {p[0]}?", "broad", planted=(p[0],)),
        Question("mixed_rare", f"configure {p[1]} for the user account", "broad", planted=(p[1],)),
        Question("rare", f"{p[2]} {p[3]}", "broad", planted=(p[2], p[3])),
        Question(
            "long",
            "After the last release the payment service started to return a timeout error "
            "for some customer requests when the cache and the database queue were busy",
            "broad",
        ),
        Question("narrow_user", common, "narrow"),
        Question("no_access", common, "nobody", sources=("jira",)),
        Question("tiny_source", common, "broad", sources=("tiny",)),
        Question("no_terms", "the and of to", "broad"),
    ]


# The keyword statement before spec 015, kept here for --baseline and as the exhaustive
# reference the relevance figures are measured against.
BASELINE_SQL = """
WITH q AS (
    SELECT nullif(array_to_string(array(
        SELECT chr(39) || replace(replace(lexeme, chr(92), chr(92) || chr(92)),
               chr(39), chr(39) || chr(39)) || chr(39)
        FROM unnest(tsvector_to_array(to_tsvector({cfg}::regconfig, %(text)s))) AS lexeme
    ), ' | '), '')::tsquery AS tsq
)
SELECT id, document_id, acl_public, acl_users, acl_groups, ts_rank(tsv, q.tsq, 1) AS score
FROM {table}, q
WHERE q.tsq IS NOT NULL AND tsv @@ q.tsq
  AND (acl_public OR %(user)s = ANY (acl_users) OR acl_groups && %(groups)s::text[])
  AND (%(sources)s::text[] IS NULL
       OR EXISTS (SELECT 1 FROM unnest(%(sources)s::text[]) AS s
                  WHERE starts_with(document_id, s || ':')))
ORDER BY score DESC, id
LIMIT %(k)s
"""

_VISIBLE_MATCHES = """
SELECT count(*) FROM {table}
WHERE tsv @@ nullif(array_to_string(array(
        SELECT quote_literal(l) FROM unnest(tsvector_to_array(
            to_tsvector({cfg}::regconfig, %(text)s))) AS l), ' | '), '')::tsquery
  AND (acl_public OR %(user)s = ANY (acl_users) OR acl_groups && %(groups)s::text[])
  AND (%(sources)s::text[] IS NULL
       OR EXISTS (SELECT 1 FROM unnest(%(sources)s::text[]) AS s
                  WHERE starts_with(document_id, s || ':')))
"""

# Share of results containing every question word that occurs in the corpus (words the
# corpus never contains cannot be matched by any result, so they are left out).
_ALL_WORDS = """
SELECT count(*) FROM {table}
WHERE id = ANY (%(ids)s)
  AND tsv @@ nullif(array_to_string(array(
        SELECT quote_literal(l) FROM unnest(tsvector_to_array(
            to_tsvector({cfg}::regconfig, %(text)s))) AS l
        WHERE EXISTS (SELECT 1 FROM {table} WHERE tsv @@ quote_literal(l)::tsquery)
      ), ' & '), '')::tsquery
"""

# Mean share of the (corpus-present) question words each result contains: a softer view
# of the same keyword evidence, informative when no result has every word (long questions).
_COVERAGE = """
WITH lx AS (
    SELECT quote_literal(l)::tsquery AS w
    FROM unnest(tsvector_to_array(to_tsvector({cfg}::regconfig, %(text)s))) AS l
    WHERE EXISTS (SELECT 1 FROM {table} WHERE tsv @@ quote_literal(l)::tsquery)
)
SELECT avg((SELECT count(*) FROM lx WHERE t.tsv @@ lx.w)::float
           / nullif((SELECT count(*) FROM lx), 0))
FROM {table} t WHERE id = ANY (%(ids)s)
"""


@dataclass
class Hit:
    id: str
    document_id: str
    public: bool
    users: list[str]
    groups: list[str]


@dataclass
class Result:
    kind: str
    text: str
    who: str
    sources: list[str] | None
    median_ms: float
    p95_ms: float
    times_ms: list[float]
    results: int
    expected: int
    hidden_returned: int
    relevance: float | None
    reference_relevance: float | None
    overlap_with_reference: float
    coverage: float | None = None
    reference_coverage: float | None = None


def _percentile(values: Sequence[float], pct: float) -> float:
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, round(pct / 100 * len(ordered) + 0.5) - 1))
    return ordered[idx]


def _allowed(hit: Hit, who: User, sources: Sequence[str] | None) -> bool:
    visible = hit.public or who.user in hit.users or bool(set(hit.groups) & set(who.groups))
    in_source = not sources or hit.document_id.split(":", 1)[0] in sources
    return visible and in_source


async def _load(url: str, table: str, rows: Iterator[Row]) -> None:
    from psycopg import AsyncConnection, sql
    from psycopg.types.json import Jsonb

    t = table
    async with await AsyncConnection.connect(url, autocommit=True) as conn:
        # Bulk load without indexes, then build the tsv GIN index once (same name and
        # definition as PgVectorStore creates). The HNSW index is irrelevant to keyword
        # search and slow to build, so the benchmark table does without it.
        for idx in (f"{t}_embedding_hnsw_idx", f"{t}_tsv_idx"):
            await conn.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(idx)))
        cols = (
            "id, document_id, position, content, metadata, acl_public, acl_users, acl_groups, "
            "embedding"
        )
        copy_sql = sql.SQL("COPY {} (" + cols + ") FROM STDIN").format(sql.Identifier(t))
        vector = "[" + ",".join(["1"] + ["0"] * 7) + "]"
        async with conn.cursor() as cur, cur.copy(copy_sql) as copy:
            for r in rows:
                await copy.write_row(
                    (
                        r.id,
                        r.document_id,
                        0,
                        r.content,
                        Jsonb({"breadcrumb": r.breadcrumb}),
                        r.public,
                        list(r.users),
                        list(r.groups),
                        vector,
                    )
                )
        await conn.execute("SET maintenance_work_mem = '256MB'")
        await conn.execute("SET max_parallel_maintenance_workers = 0")
        await conn.execute(
            sql.SQL("CREATE INDEX {} ON {} USING gin (tsv)").format(
                sql.Identifier(f"{t}_tsv_idx"), sql.Identifier(t)
            )
        )
        await conn.execute(sql.SQL("ANALYZE {}").format(sql.Identifier(t)))


def _drop(url: str, table: str) -> None:
    import psycopg
    from psycopg import sql

    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))
        # The store also keeps its sync state next to the chunks (spec 006).
        conn.execute(
            sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(f"{table}_sync_state"))
        )
        conn.execute(sql.SQL("DROP FUNCTION IF EXISTS {}()").format(sql.Identifier(f"{table}_tsv")))


async def _run(args: argparse.Namespace, url: str, table: str) -> dict[str, Any]:
    from psycopg import AsyncConnection, sql

    from openrag.core.models import Principal
    from openrag.embeddings import HashEmbedder
    from openrag.indexing.pgvector import PgVectorStore

    store = PgVectorStore(url, HashEmbedder(dimensions=8), table=table, max_pool_size=2)
    await store.open()
    started = time.perf_counter()
    try:
        await _load(url, table, generate_rows(args.chunks, args.seed))
        load_s = time.perf_counter() - started
        fmt = {"table": sql.Identifier(table), "cfg": sql.Literal(store.text_search_config)}
        baseline = sql.SQL(BASELINE_SQL).format(**fmt)
        visible_q = sql.SQL(_VISIBLE_MATCHES).format(**fmt)
        all_words_q = sql.SQL(_ALL_WORDS).format(**fmt)
        coverage_q = sql.SQL(_COVERAGE).format(**fmt)
        results: list[Result] = []
        explain: list[str] = []
        async with await AsyncConnection.connect(url, autocommit=True) as conn:

            async def base_hits(params: dict[str, Any]) -> list[Hit]:
                rows = await (await conn.execute(baseline, params)).fetchall()
                return [Hit(r[0], r[1], r[2], list(r[3]), list(r[4])) for r in rows]

            async def all_words(text: str, ids: list[str]) -> float | None:
                if not ids:
                    return None
                row = await (await conn.execute(all_words_q, {"text": text, "ids": ids})).fetchone()
                return (row[0] if row else 0) / len(ids)

            async def coverage(text: str, ids: list[str]) -> float | None:
                if not ids:
                    return None
                row = await (await conn.execute(coverage_q, {"text": text, "ids": ids})).fetchone()
                return None if row is None or row[0] is None else float(row[0])

            for q in questions(args.chunks, args.seed):
                who = USERS[q.who]
                principal = Principal(user_id=who.user, groups=set(who.groups))
                sources = list(q.sources) if q.sources else None
                params: dict[str, Any] = {
                    "text": q.text,
                    "user": who.user,
                    "groups": sorted(who.groups),
                    "sources": sources,
                    "k": TOP_K,
                }

                async def once(
                    q: Question = q,
                    principal: Principal = principal,
                    params: dict[str, Any] = params,
                ) -> list[Hit]:
                    if args.baseline:
                        return await base_hits(params)
                    hits = await store.search_keyword(q.text, principal, TOP_K, q.sources)
                    return [
                        Hit(
                            h.chunk.id,
                            h.chunk.document_id,
                            h.chunk.acl.public,
                            sorted(h.chunk.acl.users),
                            sorted(h.chunk.acl.groups),
                        )
                        for h in hits
                    ]

                hits = await once()  # warm-up
                times = []
                for _ in range(args.repeat):
                    t0 = time.perf_counter()
                    hits = await once()
                    times.append((time.perf_counter() - t0) * 1000)
                reference = hits if args.baseline else await base_hits(params)
                row = await (await conn.execute(visible_q, params)).fetchone()
                visible = row[0] if row else 0
                ids = [h.id for h in hits]
                ref_ids = [h.id for h in reference]
                relevance: float | None
                ref_relevance: float | None
                if q.planted:
                    relevant = {i for term in q.planted for i in planted(args.chunks)[term]}
                    want = min(TOP_K, len(relevant))
                    relevance = len(relevant & set(ids)) / want
                    ref_relevance = len(relevant & set(ref_ids)) / want
                elif q.kind in ("common", "single_common", "long"):
                    relevance = await all_words(q.text, ids)
                    ref_relevance = await all_words(q.text, ref_ids)
                else:
                    relevance = ref_relevance = None
                cov = await coverage(q.text, ids)
                ref_cov = await coverage(q.text, ref_ids)
                results.append(
                    Result(
                        kind=q.kind,
                        text=q.text,
                        who=q.who,
                        sources=sources,
                        median_ms=statistics.median(times),
                        p95_ms=_percentile(times, 95),
                        times_ms=times,
                        results=len(hits),
                        expected=min(TOP_K, visible),
                        hidden_returned=sum(1 for h in hits if not _allowed(h, who, q.sources)),
                        relevance=relevance,
                        reference_relevance=ref_relevance,
                        overlap_with_reference=(
                            len(set(ids) & set(ref_ids)) / len(ref_ids) if ref_ids else 1.0
                        ),
                        coverage=cov,
                        reference_coverage=ref_cov,
                    )
                )
                if q.kind == "common" and not explain:
                    stmt = baseline if args.baseline else store.keyword_statement()
                    plan = await (
                        await conn.execute(sql.SQL("EXPLAIN (ANALYZE, BUFFERS) ") + stmt, params)
                    ).fetchall()
                    explain = [r[0] for r in plan]
        all_times = [t for r in results for t in r.times_ms]
        return {
            "mode": "baseline" if args.baseline else "search_keyword",
            "chunks": args.chunks,
            "seed": args.seed,
            "repeat": args.repeat,
            "load_seconds": round(load_s, 1),
            "overall": {
                "median_ms": statistics.median(all_times),
                "p95_ms": _percentile(all_times, 95),
            },
            "questions": [asdict(r) for r in results],
            "explain_common": explain,
        }
    finally:
        await store.close()


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.0%}"


def _print(report: dict[str, Any]) -> None:
    print(
        f"mode={report['mode']} chunks={report['chunks']} seed={report['seed']} "
        f"repeat={report['repeat']} load={report['load_seconds']}s"
    )
    head = (
        f"{'kind':14} {'who':7} {'median':>8} {'p95':>8} {'results':>9} "
        f"{'hidden':>6} {'relevance':>10} {'ref':>6} {'overlap':>7} {'words':>6} {'ref':>6}"
    )
    print(head)
    print("-" * len(head))
    for r in report["questions"]:
        rel, ref = _pct(r["relevance"]), _pct(r["reference_relevance"])
        print(
            f"{r['kind']:14} {r['who']:7} {r['median_ms']:7.1f}ms {r['p95_ms']:7.1f}ms "
            f"{r['results']:>4}/{r['expected']:<4} {r['hidden_returned']:>6} {rel:>10} "
            f"{ref:>6} {r['overlap_with_reference']:>7.0%} {_pct(r['coverage']):>6} "
            f"{_pct(r['reference_coverage']):>6}"
        )
    o = report["overall"]
    print(f"overall: median {o['median_ms']:.1f} ms, p95 {o['p95_ms']:.1f} ms")
    print("\nEXPLAIN (ANALYZE, BUFFERS), first 'common' question:")
    print("\n".join(report["explain_common"]))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.keyword_search")
    parser.add_argument("--chunks", type=int, default=100_000)
    parser.add_argument("--seed", type=int, default=15)
    parser.add_argument("--repeat", type=int, default=20)
    parser.add_argument("--json", dest="json_path")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args(argv)
    url = os.environ.get(ENV_URL)
    if not url:
        print(
            f"{ENV_URL} is not set: point it at a throwaway Postgres with pgvector "
            "(the benchmark creates and drops its own table).",
            file=sys.stderr,
        )
        return 2
    if args.chunks < 1000:
        print("--chunks must be at least 1000", file=sys.stderr)
        return 2
    table = f"bench_kw_{uuid.uuid4().hex[:8]}"
    try:
        report = asyncio.run(_run(args, url, table))
    finally:
        if args.keep:
            print(f"kept table {table}", file=sys.stderr)
        else:
            _drop(url, table)
    _print(report)
    if args.json_path:
        with open(args.json_path, "w") as f:
            json.dump(report, f, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
