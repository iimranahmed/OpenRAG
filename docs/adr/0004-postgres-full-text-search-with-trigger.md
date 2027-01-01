# 0004. Keyword search with Postgres full-text search, kept current by a trigger

- **Status:** Accepted
- **Date:** 2026-12-28 (updated 2027-01-01, spec 015)
- **Related:** [PR #2](https://github.com/iimranahmed/OpenRAG/pull/2), [ADR 0001](0001-postgres-pgvector-reference-store.md), [ADR 0005](0005-check-only-startup-rebuild-by-resync.md), [issue #15](https://github.com/iimranahmed/OpenRAG/issues/15)

## Context

Hybrid retrieval (ADR 0003) needs a keyword searcher. Before this, it was an in-memory
BM25 index, rebuilt on every start and limited to one process. The chunks are already
in Postgres (ADR 0001), with their permissions.

## Decision

We will use Postgres full-text search on the chunk table itself:

- A `tsv tsvector` column, weighted: heading breadcrumb **A**, content **B**, built with
  a configurable text search configuration (`keyword_store.text_search_config`,
  default `english`; `simple` suits code and mixed languages). A GIN index serves it.
- `tsv` is computed by a `BEFORE INSERT OR UPDATE` **trigger**, not by the code that
  writes rows. The configuration a table was built with is recorded in a column
  comment and checked on start.
- Queries OR together the query's lexemes (so natural-language questions match), rank
  with `ts_rank`, and use the same permission `WHERE` clause as vector search
  (ADR 0002). Lexemes are quoted with tsquery's own escaping.

## Consequences

- One write serves both retrievers; keyword results persist across restarts and are
  shared by all API instances, with permissions enforced the same way.
- The trigger keeps `tsv` in step with `content` whatever writes the row (any code
  version, manual SQL). Writes pay the cost of building `tsv`, even when keyword search
  is turned off, so it can be turned on later without a rebuild.
- Changing the stemming language means rebuilding the table (ADR 0005).
- ~~OR-of-lexemes plus `ts_rank` ranks every row that shares a common word before
  `LIMIT`; on very large tables this can get slow
  ([#15](https://github.com/iimranahmed/OpenRAG/issues/15)).~~ Addressed by the
  update below (spec 015): only a bounded set of candidates is ranked.
- `ts_rank` is not BM25. It is called with normalization flag 1, which divides by
  1 + log(document length), so there is simple length normalization but no BM25-style
  term-frequency saturation and no corpus-wide IDF. Adequate for fusion with vector
  results; revisit if keyword quality falls short.

## Update (2027-01-01, spec 015): rank a bounded set of candidates

**Context.** Measured on a generated 1M-chunk table, any common word made keyword search
take 2–13 s: Postgres scored every row containing it before `LIMIT`.

**Decision.** The query is still Postgres full-text search with the same `tsv`, trigger,
GIN index, permission `WHERE` and `ts_rank(tsv, q, 1)`; only the candidate set changes.
A word is *common* when the planner statistics for `tsv` (`pg_stats.most_common_elems`,
kept current by `ANALYZE`) put it in at least 1% of rows. In one statement:

1. **Probe**: read up to 251 rows the caller can see; if that is all of them, match
   within them and stop (one pass for callers who see little).
2. **Rare tier**: every row with a rare question word, through the GIN index.
3. **Capped tiers**, each only while fewer than `top_k` distinct rows have been found:
   rows with every common word (skipped when the frequencies say it cannot fill up),
   rows with the two least frequent common words, rows with any common word. Each stops
   at 250 visible rows (or `top_k`) and reads the GIN index only when its words'
   frequencies add up to at most half the rows; otherwise it scans, permissions first,
   and stops at the cap (`ts_match_vq` keeps the planner from reading a very common
   word's whole posting list).
4. **Order**: rows with a rare question word first, then `ts_rank` with all question
   words, then `id`.

No schema change: tables benefit once analysed; without statistics every word is
"rare" and search behaves exactly as before. Constants: `_COMMON_LEXEME_FREQUENCY`,
`_KEYWORD_POOL`, `_INDEX_SHARE` in `pgvector.py`.

**Measured** (`make bench-keyword`, generated corpus, Postgres 16 in Docker on an Intel
Mac laptop, warm cache, 20 runs per question; p95 in ms, before → after):

| Question kind | 100k chunks | 1M chunks |
|---|---|---|
| Common words (2 questions) | 277 / 271 → 56 / 32 | 4,376 / 4,375 → 133 / 23 |
| Single common word | 170 → 25 | 2,308 → 18 |
| Rare word + common words (2) | 230 / 335 → 50 / 41 | 3,472 / 4,331 → 14 / 20 |
| Rare words only | 2 → 23 | 2 → 10 |
| Long question (15 words) | 728 → 50 | 12,689 → 38 |
| Narrow access (~1.5% visible) | 103 → 291 | 2,642 → 218 |
| Small source (1% of rows) | 132 → 249 | 3,184 → 253 |
| No access to any match | 87 → 127 | 2,917 → 1,210 |
| Overall p95 | 564 → 205 | 10,617 → 856 |

Results: 0 hidden rows returned and `min(50, visible matches)` results in every case;
planted rare-word chunks found 100% of the time (before: 5% for a question whose common
words outranked them); every result of a common-word question contains all its words
(as before).

**Consequences.**
- Questions from users who can see most of the index stay fast as it grows. Callers who
  can see little of it (narrow access, a small source, no access) still read past the
  rows they cannot see: at 1M chunks 0.2–1.2 s, and at 100k slower than before. Spec
  015's 200 ms target was narrowed to the first group (clarification 2027-01-01); the
  rest is #44, which needs a way to find a caller's rows without reading the others
  (e.g. indexes usable by the permission predicate, which
  [ADR 0002](0002-enforce-permissions-in-the-store-query.md) / spec 007 dropped).
- Results differ from the exhaustive ranking: rare-word rows first, and for common words
  the top 50 come from the first 250 matching visible rows rather than all of them.
  Long questions lose some word coverage (63% of question words per result against 81%
  at 1M).
- Rare-only questions pay a fixed ~7–20 ms for the statistics lookup and the probe.
- A large first sync should be followed by `ANALYZE` so the statistics exist.

## Alternatives considered

- **Keep the in-memory BM25 index:** fine for tests, but rebuilt on every start, not
  shared between instances, and bounded by memory.
- **OpenSearch / Elasticsearch:** better ranking (BM25, analyzers), but a second system
  to run and keep in sync, with permissions duplicated.
- **STORED generated column** (the first version in PR #2): adding one to an existing
  table rewrites the whole table under an exclusive lock, which review flagged for
  startup on large tables. The trigger was adopted to avoid that and to keep `tsv`
  correct during rolling upgrades. Since in-place upgrades were later removed
  (ADR 0005), a generated column would work again for new tables; the trigger was kept
  because it is tested and equivalent.
- **Computing `tsv` in the upsert statement:** an older writer could update `content`
  and leave a stale `tsv`.
- **`pg_search` / ParadeDB BM25 extension:** better ranking, but an extension not
  available on most managed Postgres services.
