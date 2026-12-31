# Data Model: Keyword Search Performance on Large Tables

**Feature**: [spec.md](./spec.md) · **Plan**: [plan.md](./plan.md) · **Date**: 2026-12-31

No change to the chunk table, its columns, indexes or trigger (research R2: the chosen
approach needs no schema change, so FR-008's rebuild path is not triggered). The
entities below are query-time and benchmark-only.

## KeywordQuery (per search, not stored)

Built inside the keyword search statement from the question text.

| Field | Meaning | Rules |
|---|---|---|
| `lexemes` | The question's distinct stemmed words, from `to_tsvector(text_search_config, text)` | Empty → the search returns `[]` (unchanged edge case) |
| `frequency` (per lexeme) | Estimated share of rows containing the lexeme, read from the planner statistics for the `tsv` column (`pg_stats.most_common_elems` / `most_common_elem_freqs`) | Lexemes absent from the statistics are treated as rare (frequency 0) |
| `match_query` | The tsquery that decides which rows are candidates: OR of the lexemes whose frequency is below `common_cutoff` | If no lexeme is rare: AND of all lexemes (heading matches first), capped at `pool`; then the fill tier (research R1) |
| `pool` | Maximum visible rows taken from a capped tier before ranking | Module constant `_KEYWORD_POOL`, default 2,000, confirmed by the benchmark (research R4) |
| `rank_query` | OR of all lexemes; used only for `ts_rank` | Same as today's query, so matching more words and heading matches still rank higher (FR-002) |
| `common_cutoff` | Frequency at or above which a lexeme no longer selects candidates on its own | Module constant `_COMMON_LEXEME_FREQUENCY`, default 0.01, confirmed from the benchmark (research R3); not user configuration in this feature |

Invariants:
- Every lexeme of the question contributes to the score (`rank_query`), so ranking
  quality is preserved for rows that are candidates.
- A rare lexeme always selects its rows (FR-003).
- The permission clause and the source clause are unchanged and in the same `WHERE`
  as `match_query` (FR-004, FR-005).
- When the rare-lexeme candidates visible to the caller number fewer than `top_k`, the
  search widens to the common lexemes so that the caller still receives
  min(top_k, visible matching rows) results (FR-004, SC-004).

## Benchmark entities (benchmark only; throwaway tables)

### BenchmarkCorpus

| Field | Meaning |
|---|---|
| `size` | Number of chunks (CLI `--chunks`, up to at least 1,000,000) |
| `table` | `bench_kw_<random>`; created with the real `PgVectorStore` schema; dropped at exit (also on Ctrl-C) |
| `vocabulary` | Generated technical and everyday words with a skewed (Zipf-like) frequency, plus planted rare terms |
| `sources` | Several source names (e.g. `docs`, `code`, `jira`, `tiny`) with unequal sizes; `tiny` is ≤ 1% of rows |
| `acl` | Mix of public rows, group-restricted rows, and a `narrow` group that can see ≈ 1% of rows |
| `seed` | Fixed by default so runs are reproducible |

### BenchmarkQuestion

| Field | Meaning |
|---|---|
| `kind` | `common`, `single_common`, `mixed_rare`, `rare`, `long`, `narrow_user`, `no_access`, `tiny_source`, `no_terms` |
| `text` | The question |
| `principal` | User and groups to search as |
| `sources` | Optional source filter |
| `relevant_ids` | `rare`/`mixed_rare`: the planted chunks; `common`/`single_common`/`long`: not a fixed set — relevance is precision against "contains all question words"; `narrow_user`/`no_access`/`tiny_source`: the exhaustive visible-match count (research R5) |

### BenchmarkReport

Per question kind and overall: median and 95th-percentile latency (ms), result count,
relevance (share of `relevant_ids` found in the top 50), hidden chunks returned (must be
0), and the `EXPLAIN (ANALYZE, BUFFERS)` plan of one `common` question. Printed as a
table and optionally written as JSON (`--json PATH`) so before/after runs can be
compared.
