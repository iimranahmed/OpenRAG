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
| K5 | Among scored chunks, order is `ts_rank(tsv, OR-of-all-question-words, 1) DESC, id`: more matched words and heading (weight A) matches rank higher; ties are stable. | FR-002 |
| K6 | The result MAY differ from an exhaustive ranking of all matching rows only (a) in the rare tier, by leaving out chunks with no rare question word, and (b) in the all-words tier, by which chunks containing all question words enter the capped pool. Either happens only when that tier yields at least `top_k` visible chunks; otherwise the fill tier applies (K3). | FR-006, Clarifications |
| K7 | The work per call does not grow with the number of rows that contain only common question words, beyond the capped pools (tiers 2 and 3) — except when the caller can see fewer than `_KEYWORD_POOL` matching rows, where the fill tier reads the matching rows (permission checked first, no ranking of hidden rows; research R1 "Known limit"; measured by the `no_access` benchmark kind). | FR-001, SC-001, SC-002 |
| K8 | `keyword_search=False` still raises `RuntimeError`; the in-memory keyword store is unchanged. | FR-007 |

Tiers (research R1), evaluated in one statement:

1. **Rare tier**: candidates = rows matching any rare question word.
2. **All-words tier** (only when the question has no rare word): candidates = rows
   matching all question words.
3. **Fill tier** (only when tiers above yield fewer than `top_k` visible rows):
   candidates = rows matching any question word (today's match rule), capped.

The final order is by score (K5) across the union of the tiers used; a later tier's
row can outrank an earlier tier's row if it scores higher. Tiers 2 and 3 are capped at
`_KEYWORD_POOL` visible rows (research R4); tier 2 takes heading (weight A) matches
first.
