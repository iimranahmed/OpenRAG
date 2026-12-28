# 0003. Combine retrievers with Reciprocal Rank Fusion

- **Status:** Accepted
- **Date:** 2026-12-27
- **Related:** [PR #1](https://github.com/iimranahmed/OpenRAG/pull/1), [PR #2](https://github.com/iimranahmed/OpenRAG/pull/2), [issue #10](https://github.com/iimranahmed/OpenRAG/issues/10)

## Context

Vector search finds passages with similar meaning but misses exact identifiers (error
codes, function names, ticket keys); keyword search is the reverse. Both are needed.
Their scores are not comparable: cosine similarity and `ts_rank` live on different,
query-dependent scales, so adding or averaging them needs per-corpus tuning.

## Decision

We will run every configured searcher in parallel (`HybridRetriever`), take up to
`candidates_per_store` results from each (default 50, at least `top_k`), and merge them
with **Reciprocal Rank Fusion**: each chunk scores Σ 1 / (k + rank) over the lists it
appears in, with k = 60 (`retrieval/fusion.py`). Searchers are separate from writers
(`Searcher` protocol, `build_index`), so one Postgres table can be written once and
searched twice (vector and keyword).

## Consequences

- No score calibration or tuning; adding a retriever is adding a `Searcher`.
- Only ranks are used, so a much stronger match in one list counts the same as a weak
  first place; fused scores are not meaningful on their own (results are labelled
  `retriever: "rrf"`).
- A chunk found by both retrievers is rewarded, which is usually what we want.
- Fine-grained relevance is left to a reranking step
  ([#10](https://github.com/iimranahmed/OpenRAG/issues/10)).

## Alternatives considered

- **Weighted sum of normalised scores:** can be better when tuned, but needs per-corpus
  weights and normalisation that breaks on outliers.
- **A single retriever:** simpler, but loses either exact-term or semantic recall.
