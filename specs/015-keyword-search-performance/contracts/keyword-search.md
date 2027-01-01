# Contract: Keyword search behaviour (PgVectorStore.search_keyword)

**Feature**: [spec.md](../spec.md) · **Plan**: [plan.md](../plan.md)

The method signature, the `PgKeywordSearcher` adapter, the `pg_fts` retriever label and
the HTTP API (`/v1/search`, `/v1/query`) do not change. What changes is which rows are
scored. These are the guarantees callers and tests rely on.

```python
async def search_keyword(
    self, query: str, principal: Principal, top_k: int, sources: Sequence[str] | None = None
) -> list[ScoredChunk]
```

| # | Guarantee | Spec |
|---|---|---|
| K1 | A question with no searchable words returns `[]` without error. | Edge cases |
| K2 | Every returned chunk is visible to `principal` (public, user listed, or a shared group) and, when `sources` is given, belongs to one of them. The check is in the same SQL statement as the match. | FR-004, FR-005 |
| K3 | The result has `min(top_k, M)` chunks, where `M` is the number of chunks visible to `principal` (and within `sources`) that contain at least one question word. Hidden chunks and other sources never reduce it. | FR-004, FR-005, SC-004 |
| K4 | Every chunk containing a rare question word (one below the common cutoff) is eligible, and such chunks are scored with all question words. | FR-003 |
| K5 | Chunks containing a rare question word come first (FR-003: chunks matching only common words cannot crowd them out); within each group, order is `ts_rank(tsv, OR-of-all-question-words, 1) DESC, id`: more matched words and heading (weight A) matches rank higher; ties are stable. *(Implementation change: the plan ranked by score alone across tiers; the benchmark showed rows with several common words outranking the rare-word rows, violating FR-003.)* | FR-002, FR-003 |
| K6 | The result MAY differ from an exhaustive ranking of all matching rows only (a) by the rare-word-first order (K5), and (b) in the capped tiers, by which visible chunks enter the pool (the first `_KEYWORD_POOL` found). Capped tiers run only while the earlier tiers give fewer than `top_k` visible chunks (K3). | FR-006, Clarifications |
| K7 | The work per call does not grow with the number of rows that contain only common question words, beyond the capped pools — except for callers who can see few of the matching rows (narrow access, a small source, no access), whose capped scans or visible-rows probe read up to the whole table once (permission checked first, hidden rows never ranked; research R1 "Known limit"; measured by the `narrow_user`, `tiny_source` and `no_access` benchmark kinds). | FR-001, SC-001, SC-002 |
| K8 | `keyword_search=False` still raises `RuntimeError`; the in-memory keyword store is unchanged. | FR-007 |

Tiers (research R1, as implemented), evaluated in one statement:

0. **Visible-rows probe**: read at most `_KEYWORD_POOL` + 1 rows the caller can see. If
   that is all of them, match within those rows (rare-word rows first) and skip tiers
   1–4.
1. **Rare tier**: rows matching any rare question word, through the GIN index, uncapped.
2. **Every-word tier** (if tier 1 gives fewer than `top_k`): rows containing every
   common question word. Skipped when it would need a scan and the word frequencies
   estimate far fewer than `top_k` such rows (long questions).
3. **Pair tier** (if still fewer; questions with 3+ common words): rows containing the
   two least frequent common words.
4. **Fill tier** (if still fewer): rows containing any common question word.

Tiers 2–4 stop after `max(_KEYWORD_POOL, top_k)` visible rows (`_KEYWORD_POOL` = 250,
research R4). Each reads the GIN index when its words' frequencies add up to at most
half the rows (`_INDEX_SHARE`), otherwise it scans the table (permission checked before
matching) and stops at the cap. *(Implementation change: the planned heading-first
tier was dropped: with common words it reads the words' whole posting lists, the cost
this feature removes. Heading matches still rank first among candidates (K5).)*
