# Research: Keyword Search Performance on Large Tables

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-31

No `NEEDS CLARIFICATION` items remain (Q1 answered 2026-12-31: results may differ from
the exhaustive ranking if measured relevance holds; see the spec's Clarifications).

## Measurement setup (exploratory, for this plan)

A throwaway `pgvector/pgvector:pg16` container (Postgres 16.16, Docker defaults,
Intel Mac laptop, warm cache, parallel workers off). One table with the production
columns that matter here (`content`, `tsv` with a GIN index, `acl_public`,
`acl_users`, `acl_groups`, `document_id`), **1,000,000 rows**, 50 words each from a
30,000-word vocabulary with a heavily skewed distribution (`term1` is in 98% of rows,
`term2`/`term3`/`term5` in most rows, `term20000+` in well under 1%). Queries use the
production statement shape (OR of quoted lexemes, `ts_rank(tsv, q, 1)`, the permission
clause, `ORDER BY score DESC, id LIMIT 50`). Median of 5–7 timed runs after a warm-up.
"Broad" user: sees ~20% of rows. In the first run (R1 table) the "narrow" user's
group was 1% of rows but 20% of rows were public, so it saw ~21%; for the R4 runs
public rows were cut to 1%, so "narrow" saw ~2%.

The benchmark this feature adds (R5) replaces this ad-hoc setup with the real
`PgVectorStore` schema and a reproducible corpus; the plan's targets are checked there,
not here.

### Baseline (today's query) at 1M rows

| Question kind | Example | Median |
|---|---|---|
| Rare words only | `term25000 term28000` | 7 ms |
| Common words only | `term1 term2 term3 term5` | 1,560–1,710 ms |
| Mixed (one rare + common) | `term1 term2 term20000 term3` | 2,590–2,710 ms |
| Single common word | `term1` | 1,390–2,060 ms |

This confirms #15: any common word makes Postgres score (detoast and `ts_rank`) most
of the table before `LIMIT`. Rare-only questions are already fast because the GIN index
returns few rows.

## R1. How to bound the candidate set (FR-001..FR-003, FR-006; SC-001..SC-003)

**Decision**: a **tiered candidate set**, chosen per question from the lexemes'
estimated frequencies, always **ranked with all question words**:

1. **Rare tier** — if the question has any lexeme whose estimated frequency is below the
   common cutoff (R3), candidates are the rows matching any rare lexeme. Common words
   still contribute to `ts_rank`, so among rows with the rare word, those that also
   contain the common words rank higher (FR-002), and the rare word can never be
   crowded out (FR-003).
2. **All-words tier** — if every lexeme is common, candidates are rows matching **all**
   question words, plus rows matching them in a heading (weight A), capped at a pool of
   `N` rows (R4) before ranking.
3. **Fill tier** — if the tiers above give fewer than `top_k` rows visible to the
   caller (narrow access, small source filter, or a rare word with few hits), the
   remaining slots are filled from rows matching any question word, again capped at a
   pool of `N` visible rows, so FR-004/K3 (`min(top_k, visible matches)`) holds
   without scoring the whole table.

**Measurements** (first run, 1M rows; "pruned" = tiers 1–2 without the pool cap):

| Question | Baseline | Rare/all-words tiers | Pool of 2,000 any-word matches |
|---|---|---|---|
| Common words, broad | 1,713 ms | 344 ms (same top 50) | 224 ms (0% overlap) |
| Mixed, broad | 2,705 ms | **12 ms** | 296 ms (0% overlap) |
| Mixed, narrow | 2,585 ms | **14 ms** | 301 ms |
| Rare only | 7 ms | 9–11 ms | 6–8 ms |
| Single common word, broad | 2,057 ms | 4,180 ms (uncapped AND = OR) | 178 ms (4% overlap) |

Reading: the rare tier turns mixed questions from seconds into milliseconds. All-common
questions cannot be fixed by choosing words alone (a single common word matches 98% of
rows), so tier 2 needs the pool cap; the cap must be applied to rows that match *all*
words (not any word, which loses ranking quality, see the 0–4% overlap of the naive
pool). The capped all-words tier is measured in R4.

For mixed questions the top 50 differ from the exhaustive ranking by design (18–34%
overlap): the exhaustive ranking fills the top with rows that repeat common words and
lack the rare one; the tiered result returns the rows with the rare word, ranked by all
words. This is the behaviour FR-003 asks for and the Clarification allows.

**Known limit — callers who can see few or none of the matches**: the fill tier's cap
counts *visible* rows, so when a caller can see fewer than `N` rows matching any
question word, it reads every matching row to find them. The permission clause is the
cheaper qual, so Postgres checks it before `@@` and invisible rows are not detoasted or
ranked, but the rows are still read. The benchmark therefore includes a `no_access`
question kind (a user who sees none of the matches) alongside `narrow_user`, and
SC-001 applies to it (spec Edge Cases). If it misses the target, the fallback is to
cap the fill tier's *scanned* rows as well (`LIMIT` on the pre-ACL candidate scan),
which trades exactness of K3 for those callers and therefore needs a spec decision; it
is not adopted in advance.

**Rationale**: it bounds the work by the number of rows sharing the *rarest* useful
words, which stays small as the table grows; it keeps today's scoring function, so
ranking among candidates is unchanged; it needs no schema change (statistics already
exist, R2); the permission and source clauses stay in the same `WHERE` (ADR 0002).

**Alternatives considered**:
- **Rank only the first N GIN matches of the OR query** (the issue's first idea):
  fastest for all-common questions, but which N rows are taken is arbitrary (physical
  order), so for mixed questions the rare-word rows are usually not among them (0%
  overlap measured) — violates FR-003.
- **Minimum-should-match (require ≥ m of n words)**: expressible only as an OR of
  m-combinations in tsquery; combinatorial for long questions, and a single-word or
  all-common question is unchanged. Tier 2 (all words) is its useful special case.
- **AND first, then relax to OR**: same as tier 2 for all-common questions, but for
  mixed questions AND is often empty and the OR fallback is the slow path again.
- **`ts_rank_cd` or a cheaper ranking function**: the cost is reading (detoasting) each
  matching row's `tsv`, not the arithmetic; changes ranking without bounding work.
- **RUM index (ordered by rank inside the index)**: extension not available on most
  managed Postgres services, and a new index type to check at startup.
- **BM25 engines (OpenSearch, `pg_search`)**: out of scope (spec Assumptions, ADR 0004).
- **Statement timeout / time-boxed search**: bounds latency but returns arbitrary
  partial results.

## R2. Where the word frequencies come from (FR-001, FR-008)

**Decision**: read them from the planner statistics Postgres already keeps for the
`tsv` column: `pg_stats.most_common_elems` and `most_common_elem_freqs`, filled by
`ANALYZE` (autovacuum runs it as the table changes). A lexeme not listed there is
rare by definition (its frequency is below the least common listed element). Lookup is
done inside the same statement (one round trip); measured overhead ≈ 2–5 ms.

**Rationale**: no new table, column, trigger or index, so FR-008's rebuild path is not
needed, startup stays check-only and existing tables benefit immediately once analysed.

**Edge cases**:
- **Never analysed** (brand-new table before autovacuum): no statistics → every lexeme
  is "rare" → rare tier = today's OR query. Correct, and the table is small at that
  point. The benchmark runs `ANALYZE` after loading.
- **Statistics target**: the default (100) keeps up to ~1,000 most-common lexemes per
  column (measured: 1,000), which comfortably covers words above a 1% cutoff.
- **`pg_stats` visibility**: the view only shows rows for tables the current role can
  read, which the application role always can.

**Alternatives considered**: a lexeme-frequency table maintained by the trigger (exact,
but a schema change, write cost on every upsert, and a rebuild for existing tables);
`ts_stat()` at query time (scans the whole table — the problem we are fixing).

## R3. The common cutoff (FR-003, SC-001, SC-003)

**Decision**: a lexeme is "common" when its estimated frequency is ≥ **1%** of rows,
as a module constant (`_COMMON_LEXEME_FREQUENCY = 0.01`) in `pgvector.py`, with the
value confirmed (or adjusted) from the benchmark before merge. Not user configuration in
this feature (constitution V: no knob without a need).

**Rationale**: at 1M chunks, a 1% word matches ~10,000 rows; scoring that many is
within the latency target, while words above it are the ones that blow it up. The
benchmark reports latency and relevance for 0.5%, 1% and 2% so the choice is recorded
with evidence.

## R4. Pool size for the all-words and fill tiers (SC-001, SC-003, SC-004)

**Decision**: cap each tier's candidate pool at **N = 2,000 visible rows**
(`_KEYWORD_POOL = 2000`, 40× the default `top_k`), confirmed from the benchmark.

**Measurements** (1M rows after `VACUUM ANALYZE`; narrow user sees ~2% of rows;
all-words tier capped at 2,000 visible rows; "overlap" and "all words" compare the top
50 with the exhaustive baseline):

| Question | Baseline | All-words pool 2,000 (default plan) | Same, bitmap scans off |
|---|---|---|---|
| `term1 term2 term3 term5`, broad | 2,926 ms | **144 ms** | 270 ms |
| same, narrow | 2,597 ms | **252 ms** | 969 ms |
| `term1`, broad | 1,604 ms | **116 ms** | 32 ms |
| same, narrow | 1,537 ms | **211 ms** | 84 ms |

An earlier run (before `VACUUM`, pools of 1,000 and 5,000) gave 109–300 ms and
158–503 ms; in every run **50/50 returned rows contained all question words**, so the
keyword evidence FR-002 ranks on is preserved; overlap with the exhaustive top 50 was
0–50%, i.e. the cap changes which equally-matching rows win ties on term frequency and
length (allowed by the Clarification, measured as precision in R5).

**Risk (recorded, not hidden — constitution V)**: all-common questions from users with
narrow access measured ~210–250 ms, slightly above SC-001's 200 ms p95, and neither
planner setting wins everywhere (bitmap scans help multi-word questions, hurt
single-word ones). The benchmark's 1M run decides the final pool size (1,000 vs 2,000)
and whether one planner option is set locally for the all-words branch; if SC-001 is
still missed for that question kind, the PR reports the figure and the ADR records it
rather than adding complexity (e.g. a lexeme-frequency table) without a decision.

**Rationale**: the pool bounds the detoast-and-rank work; requiring all words in tier 2
means every pooled row is an equally strong keyword match on word presence, so the cap
only affects ties broken by term frequency and length. Heading (weight A) matches are
added to the pool first so FR-002's heading preference survives the cap.

## R5. The benchmark (FR-009, FR-010; SC-005, SC-006)

**Decision**: `benchmarks/keyword_search.py` (repo root, not in the package), run with
`make bench-keyword` against `OPENRAG_BENCH_PG_URL` (contract:
[benchmark-cli.md](./contracts/benchmark-cli.md)). It:
- creates the table through `PgVectorStore` itself (real schema and trigger) with a
  hash embedder (embeddings are irrelevant to keyword search and expensive to compute),
  then bulk-loads rows with `COPY` and runs `ANALYZE`;
- generates text from a seeded Zipf-like vocabulary mixing everyday and technical words
  (so `english` stemming behaves realistically), with planted rare terms whose chunks
  are the known-relevant set for `rare` and `mixed_rare` questions;
- assigns sources (`docs`, `code`, `jira`, `tiny` ≤ 1%) and permissions (public share,
  group-restricted rows, a `narrow` group seeing ~1%);
- times `PgVectorStore.search_keyword` per question kind, and with `--baseline` times
  the pre-015 exhaustive statement on the same corpus (kept in the benchmark only).

**Relevance measure (SC-003)**, per question kind:
- `rare`, `mixed_rare`: recall of the planted relevant chunks in the top 50 (target:
  no loss; 100% when ≤ 50 planted).
- `common`, `single_common`, `long`: precision of the top 50 against "contains all
  question words" (the keyword evidence FR-002 ranks on); before = exhaustive result,
  after must be ≥ 95% of before.
- `narrow_user`, `no_access`, `tiny_source`: result count = `min(50, visible matches)` and 0 hidden
  rows (SC-004), checked against an exhaustive count query.

A 2,000-chunk run is part of the integration tests (marked `integration`), so the
benchmark code itself cannot rot; the 100k and 1M runs are manual.

**Alternatives considered**: a public dataset (licence and download size; the skew is
what matters and is easy to generate); pytest-benchmark (adds a dependency and is built
for micro-benchmarks, not 1M-row setups).

## R6. Docs and ADR (FR-012)

**Decision**: amend ADR 0004 with a dated "Update (spec 015)" section: the tiered
candidate set, the statistics source, cutoff and pool values, the before/after table,
and the trade-off (results differ from exhaustive ranking where the Clarification
allows). Replace the "can get slow" consequence. No new ADR: the decision to use
Postgres full-text search is unchanged. README's keyword-search note mentions that
`ANALYZE` statistics drive the speed-up (autovacuum handles it; a bulk load benefits
from a manual `ANALYZE`).

## R7. Implementation results (2027-01-01)

Measured with the benchmark (R5) on the real `PgVectorStore` schema; full before/after
table in [ADR 0004](../../docs/adr/0004-postgres-full-text-search-with-trigger.md)
("Update (spec 015)"). The ad-hoc measurements in R1/R4 turned out optimistic: on the
real, wider rows the first implementation (as planned) still took 0.7–2.3 s for
common-word questions at 1M and 5.9 s for a caller with no access (three full passes).
Changes made, in order, each measured on a kept 1M table:

| Change | Why |
|---|---|
| Capped tiers read the GIN index only when their words' frequencies add up to ≤ 50% of rows; otherwise a scan with permissions checked first and `ts_match_vq` (not indexable), stopping at the cap | A bitmap for a word in most rows costs as much as the old query, before `LIMIT` applies |
| Heading-first tier dropped | Same cost: it reads the common words' whole posting lists. Heading matches still rank first among candidates |
| Every-word tier skipped when estimated (independence) rows < `top_k`/4 and it would scan | A 15-word question has no row with every word; the scan read the whole table for nothing |
| New tier: the two least frequent common words; fill tier uses common words only | Long questions got arbitrary any-word rows; rare-word rows are already complete in tier 1 |
| Rows with a rare question word rank first | With `ts_rank` alone, rows with three common words outranked the planted rare-word rows (FR-003) |
| Visible-rows probe (≤ pool + 1 rows) | A caller who sees nothing made every capped tier read the whole table (3 passes) |
| Pool 250 instead of 2,000 | 1M, broad user: 2,000 → 186–191 ms, 500 → 190–260 ms, 250 → 43–49 ms for common questions; narrow access 1.75 s → 0.60 s → 0.30 s. Relevance unchanged (all-words share 100%) |
| Tier gates count distinct ids | A row found by two tiers could skip the fill tier and return fewer than `min(k, visible)` (K3) |

Final figures against the spec (1M chunks unless noted):

| Criterion | Result | Met? |
|---|---|---|
| SC-001 p95 ≤ 200 ms | Broad-user kinds 10–133 ms; narrow access 218 ms, small source 253 ms, no access 1,210 ms; overall p95 856 ms | **No** for callers who see little of the index |
| SC-002 ≤ 2× from 100k to 1M | Overall p95 205 → 856 ms (4.2×); broad-user kinds ≤ 2.4× (common question 56 → 133 ms) | **No** overall |
| SC-003 relevance ≥ 95% of before, no rare-word loss | Planted recall 100% (before 100% and 5%); all-words share 100% (= before); long question: all-words share 0% before and after (measure not applicable); word coverage 63% vs 81% | Yes on the spec's measure; long questions lose coverage |
| SC-004 `min(50, visible)` and 0 hidden | All kinds, both sizes | Yes |
| SC-005 one command, 0 tables left | `make bench-keyword`; interrupted runs clean up too | Yes |
| Edge case: no-access caller "quickly" (within SC-001) | 865 ms median, 1,210 ms p95 (before 2.4 s / 2.9 s) | **No** |

At 100k, callers who see little are slower than before (narrow access p95 103 → 291 ms,
small source 132 → 249 ms, no access 87 → 127 ms), and rare-only questions pay ~7–20 ms
for the statistics lookup and the probe. These need a user decision (see the PR).
