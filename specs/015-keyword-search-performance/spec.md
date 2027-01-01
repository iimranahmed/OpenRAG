# Feature Specification: Keyword Search Performance on Large Tables

**Feature Branch**: `015-keyword-search-performance`

**Created**: 2026-12-31

**Status**: Draft

**Input**: User description: "Issue #15 — Postgres keyword search ORs the query's lexemes and sorts by `ts_rank`, so on a large table a common word (e.g. "configur", "servic") can match most rows and every match is ranked before `LIMIT` applies. Search latency then grows with table size. Raised in the final review of #2. Not a correctness issue and not visible at current sizes. Approach to specify and measure: build a realistic benchmark corpus (~1M chunks), check `EXPLAIN ANALYZE`, then bound the candidate set (e.g. rank only the top-N GIN matches, or require a minimum number of matching terms) without losing natural-language recall."

**Tracking**: [#15](https://github.com/iimranahmed/OpenRAG/issues/15) · raised in the final review of [PR #2](https://github.com/iimranahmed/OpenRAG/pull/2); noted as a consequence in [ADR 0004](../../docs/adr/0004-postgres-full-text-search-with-trigger.md)

## Background

Keyword search (ADR 0004) turns the question into its stemmed words, ORs them so a
natural-language question matches any chunk sharing a word, scores every matching chunk,
and keeps the best ones. The permission rule (ADR 0002) and the optional source filter
run in the same query. With a common word in the question, almost every chunk matches,
so the work per search grows with the size of the table even though only the top
results (50 by default, as candidates for hybrid fusion) are kept.

## Clarifications

### Session 2026-12-31

- Q: May the top results differ from today's exhaustive ranking? → A: Yes, as long as
  measured relevance on the benchmark is at least 95% of today's and rare-word matches
  are never lost (FR-006, SC-003).

### Session 2027-01-01

- Q: The 1M benchmark meets 200 ms for callers who can see most of the index, but not
  for callers who can see little of it (narrow access 218 ms, small source 253 ms, no
  access 1,210 ms). Accept, add ACL/source indexes (schema change), or cap the scan
  (breaks min(50, visible))? → A: Accept for this feature: SC-001 and SC-002 apply to
  callers who can see most of the index; narrow-access, small-source and no-access
  callers are recorded and moved to #44, which will specify indexes for them.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Keyword search stays fast as the index grows (Priority: P1)

An organisation indexes a large amount of content (around a million chunks across its
sources). A user asks a natural-language question containing common words ("How do I
configure the payment service?"). Keyword search returns its candidates quickly, about
as fast as it does on a small index, instead of slowing down in proportion to the
number of chunks that share a common word.

**Why this priority**: It is the problem in the issue. Keyword search runs on every
hybrid search and every `/v1/query`, so its latency is added to every answer.

**Independent Test**: Load the benchmark corpus (US3) at ~1M chunks, run the benchmark
question set, and compare keyword-search latency with the targets in SC-001 and SC-002
and with the same run before the change.

**Acceptance Scenarios**:

1. **Given** a ~1M-chunk index and a question whose words include several very common
   ones, **When** a user runs keyword search, **Then** results come back within the
   SC-001 target.
2. **Given** the same question set on a 100k-chunk and a 1M-chunk index, **When** the
   benchmark runs, **Then** latency on the larger index stays within the SC-002 growth
   bound rather than growing in proportion to the corpus.
3. **Given** a question made only of common words (e.g. "how to configure the
   service"), **When** a user searches, **Then** they still get results (the search
   does not come back empty because every word is common).

---

### User Story 2 - Faster search finds the same relevant content, for every user (Priority: P1)

The same users get results that are as good as before: chunks that matched the most
question words, or matched in a heading, still rank near the top; a rare, specific word
in the question (an error code, a product name) still finds the few chunks that contain
it; and a user who can see only a small share of the matching content still gets their
matching chunks instead of an empty or shortened list.

**Why this priority**: Speed bought by silently losing relevant results, or by hiding
results from users with narrow access, would be a regression in what the product
promises (constitution Principle I: permission-aware retrieval; visible results must
not be lost to hidden ones).

**Independent Test**: Run the benchmark's labelled question set before and after the
change and compare how many known-relevant chunks are found in the top results
(SC-003); run the restricted-user scenarios against the real database (SC-004).

**Acceptance Scenarios**:

1. **Given** a question mixing a rare word with common words, **When** a user
   searches, **Then** the chunks containing the rare word are in the results.
2. **Given** a user who can see only a small fraction (e.g. 1%) of the chunks that
   match a common word, **When** they search, **Then** they get up to the requested
   number of their own visible matching chunks; hidden chunks never appear and never
   reduce how many visible matches they receive.
3. **Given** a search restricted to some sources, **When** the matching chunks of
   those sources are few compared with all matches, **Then** the user gets those
   sources' matching chunks (up to the requested number).
4. **Given** the labelled question set, **When** it runs after the change, **Then**
   the share of known-relevant chunks found in the top results meets SC-003 compared
   with the run before the change.
5. **Given** a small index (today's typical size), **When** users search, **Then**
   results are the same as before or differ only where SC-003 allows.

---

### User Story 3 - Maintainers can measure keyword search at scale, repeatably (Priority: P2)

A maintainer (or reviewer) wants to know how keyword search behaves at scale, now and
after any future change to it. With one documented command they build a realistic
benchmark corpus of a chosen size in a throwaway database, run the benchmark question
set, and get latency figures (median and 95th percentile) plus the relevance measure,
along with the query plan for a representative common-word question.

**Why this priority**: The change has to be measured before and after (the issue asks
for it), and the same tool guards against regressions later. It is not user-facing.

**Independent Test**: Run the benchmark command at a small size (e.g. 10k chunks) on a
clean database; it completes, prints the figures and leaves no tables behind.

**Acceptance Scenarios**:

1. **Given** a running test database, **When** the maintainer runs the benchmark at a
   chosen size, **Then** it builds the corpus, runs the question set, and reports
   median and 95th-percentile keyword-search latency and the relevance measure.
2. **Given** the benchmark corpus, **When** it is built, **Then** it contains
   natural-language and code-like text with a realistic spread of common and rare
   words, several sources, and a mix of public and restricted content (including
   users who can see only a small share).
3. **Given** the benchmark has finished (or was interrupted), **When** the maintainer
   checks the database, **Then** the benchmark's tables are removed, and the user's
   own index tables were never touched.
4. **Given** the normal test suite, **When** it runs locally or in CI, **Then** the
   million-chunk benchmark does not run as part of it (a small-size run may).

---

### Edge Cases

- A question with no searchable words (only stop words or punctuation) still returns an
  empty list without error, as today.
- A question with a single word that matches most of the index still returns quickly
  and returns the best-ranked matches.
- Very long questions (many distinct words) do not make search slower than the SC-001
  target.
- A user in no groups, with no public content matching, gets an empty list even when
  hidden content matches heavily. This case is measured in the benchmark; making it
  fast is #44 (clarification 2027-01-01).
- An index built before this change keeps working at startup without being altered
  (constitution Principle IV); if the improvement needs a schema change, such a table
  still searches correctly, and the operator is told how to rebuild it (drop and
  re-sync) to benefit.
- Changing `keyword_store.text_search_config` (e.g. `simple` for code) keeps working
  with the improvement.
- Ties in score are still returned in a stable order.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Keyword search on a large index MUST NOT need to score every chunk that
  shares a common word with the question; the work per search MUST be bounded so that
  latency meets SC-001 and SC-002.
- **FR-002**: Keyword search MUST still accept natural-language questions: a chunk
  matching any of the question's words remains eligible, and chunks matching more of
  the question's words, or matching in a heading, MUST still rank higher than chunks
  matching fewer.
- **FR-003**: Chunks containing a rare question word MUST NOT be crowded out by
  chunks that only match common words.
- **FR-004**: The permission rule MUST stay in the same database query as the search
  (ADR 0002, constitution Principle I). Hidden chunks MUST never be returned, and MUST
  NOT reduce the number of visible matching chunks a user receives below
  min(requested count, visible matching chunks).
- **FR-005**: The source filter MUST keep working the same way, with the same
  guarantee as FR-004: other sources' matches MUST NOT reduce the number of matches
  returned from the selected sources.
- **FR-006**: The top results MAY differ from today's exhaustive ranking, provided the
  relevance measure on the benchmark question set meets SC-003 and no rare-word
  question loses its relevant chunks (FR-003).
- **FR-007**: The behaviour of other stores MUST NOT change: the in-memory keyword
  store, vector search and hybrid fusion return the same results as before.
- **FR-008**: Startup MUST stay check-only (ADR 0005). If the improvement needs
  anything new in the table schema, a table created before the change MUST still open
  and search correctly, and the operator MUST be told (log message and upgrade note)
  that dropping and re-syncing the table enables the improvement.
- **FR-009**: A benchmark MUST be provided that builds a realistic corpus of a chosen
  size (up to at least ~1M chunks) in a throwaway table, runs a fixed question set
  including common-word, rare-word, mixed, restricted-user and source-filtered
  questions, and reports median and 95th-percentile latency, the relevance measure, and
  the query plan of a representative common-word question. It MUST clean up after
  itself and MUST NOT run as part of the default test suite.
- **FR-010**: The benchmark question set MUST include known-relevant chunks for each
  question so relevance can be measured without human judging at run time.
- **FR-011**: Automated tests against the real database MUST cover: common-word-only
  questions still return results; a rare word is found alongside common words; a user
  who sees a small share of matches still gets the requested number of visible
  matches; the source filter returns the selected sources' matches; ranking still
  prefers more matched words and heading matches; questions with no searchable words
  return an empty list.
- **FR-012**: ADR 0004 MUST be updated (or a new ADR recorded) with the chosen way of
  bounding the work, the measured before/after figures, and the trade-offs; the
  "can get slow" consequence MUST be revised to match.

### Key Entities

- **Keyword search request**: the question text, the caller's identity and groups, the
  optional source filter and the number of results wanted (50 candidates by default
  for hybrid search).
- **Benchmark corpus**: a generated set of chunks of a chosen size, with sources,
  access rules and a realistic word distribution, stored in a throwaway table.
- **Benchmark question set**: fixed questions of different kinds, each with its
  known-relevant chunks.
- **Benchmark report**: latency figures (median, 95th percentile) per question kind and
  overall, the relevance measure, and a representative query plan.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: On the ~1M-chunk benchmark corpus, keyword search returns its 50
  candidates with a 95th-percentile latency of at most 200 ms for callers who can see
  most of the index, across every question kind including common-word and long
  questions, measured in the reference environment (the project's Docker Compose
  Postgres on a developer laptop, warm cache). Narrow-access, small-source and
  no-access callers are measured and reported but not held to this target; see #44
  (clarification 2027-01-01).
- **SC-002**: For the same callers as SC-001, going from a 100k-chunk to a 1M-chunk
  corpus (10× the content) increases 95th-percentile keyword-search latency by at most
  2×.
- **SC-003**: On the labelled question set, relevance is at least 95% of the
  figure before the change, measured per question kind: for questions with a planted
  rare word, the share of its known-relevant chunks found among the 50 candidates (no
  rare-word question may lose any); for questions made only of common words, the share
  of the 50 candidates that contain every question word (the keyword evidence ranking
  rests on).
- **SC-004**: In 100% of restricted-user and source-filtered benchmark questions, the
  user receives min(50, their visible matching chunks) results, and 0 hidden chunks are
  returned.
- **SC-005**: The benchmark at 1M chunks can be built and run by a maintainer with one
  documented command, and leaves 0 tables behind.
- **SC-006**: The before/after figures for SC-001 to SC-004 are recorded in the ADR and
  the pull request.

## Assumptions

- The default candidate count stays 50 per store (retrieval `top_k`); questions asked
  through `/v1/query` and `/v1/search` both benefit.
- The corpus is generated, not downloaded: no external dataset or licence is needed.
  Its word distribution is skewed like real text (a few very common words, a long tail
  of rare ones), built from technical and everyday vocabulary.
- The latency target is for keyword search alone (the database query), not the whole
  request; embedding and answer generation are out of scope.
- Postgres full-text search stays the keyword engine (ADR 0004). Replacing it with
  BM25 engines or extensions (OpenSearch, `pg_search`) is out of scope.
- Exact `ts_rank` scores are an internal detail: callers rely on the order and on
  fusion, not on score values.
- A solution that needs no schema change is preferred; one that needs a new index or
  column is acceptable under FR-008 (rebuild by re-sync, ADR 0005).
- The reference environment is documented with the benchmark; figures on other
  hardware are reported, not gated.
