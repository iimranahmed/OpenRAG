# Feature Specification: Detect an Embedding Model Change

**Feature Branch**: `005-embedding-model-check`

**Created**: 2026-12-29

**Status**: Draft

**Input**: User description: "Issue #22 — Detect an embedding model change, not just a size change. On startup PgVectorStore checks only the embedding dimension of an existing table. Switching to a different model with the same dimension isn't detected, so old and new vectors end up in one table and vector search degrades silently. Expected: record the embedding provider and model with the table (e.g. a column comment, like the text-search config marker) and raise SchemaMismatchError with the drop-and-re-sync hint when it changes. Update ADR 0005 when fixed."

**Tracking**: [#22](https://github.com/iimranahmed/OpenRAG/issues/22) · ADR 0005 (check-only startup; rebuild by re-sync) · prerequisite for [#32](https://github.com/iimranahmed/OpenRAG/issues/32) (Ollama embeddings by default)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Changing the embedding model is caught at startup (Priority: P1)

An operator switches the embedding model in the configuration (for example from one
768-dimension model to another, as #32 will do). On the next start, OpenRAG refuses to
use the existing index and explains that it was built with a different model and how to
rebuild it, instead of silently mixing incompatible vectors and returning poor results.

**Why this priority**: Mixed vectors don't fail; search just gets quietly worse. Nobody
notices until users complain, and nothing points to the cause. The planned switch to
Ollama embeddings (#32) makes this likely.

**Independent Test**: Build an index with model A, restart configured with model B of the
same size: startup is refused with a message naming both models and the rebuild steps.

**Acceptance Scenarios**:

1. **Given** an index built with embedding model A, **When** OpenRAG starts configured
   with a different model B of the same size, **Then** it refuses to start with an error
   naming A and B and how to rebuild (drop the table and sync again, or use another table).
2. **Given** an index built with model A, **When** OpenRAG starts configured with model A,
   **Then** it starts normally.
3. **Given** an index built with provider P1 and model name M, **When** OpenRAG starts with
   provider P2 and the same model name M, **Then** it is treated as a different model.
4. **Given** no index yet, **When** OpenRAG creates it, **Then** the model it was built
   with is recorded so later changes can be detected.

---

### User Story 2 - Indexes built before this feature (Priority: P2)

An operator upgrades OpenRAG with an existing index that has no record of which model
built it. OpenRAG starts as before but warns, on every start, that the index's embedding
model can't be verified and that rebuilding it (drop and re-sync) enables the check.
Nothing is changed on the index; once it is rebuilt, the model is recorded and verified.

**Why this priority**: Affects every existing installation once, at upgrade time.

**Independent Test**: Start against an index created by the previous version; the
behaviour matches the chosen option, and a rebuilt index is verified as in US1.

**Acceptance Scenarios**:

1. **Given** an index without a recorded model, **When** OpenRAG starts, **Then** it
   starts and logs a warning naming the index, saying the model can't be verified and how
   to rebuild; the index is not changed.
2. **Given** that index is dropped and rebuilt, **When** OpenRAG starts again, **Then**
   the model is recorded and verified as in US1.

### Edge Cases

- **Model and size both change**: the existing size check already refuses; the message
  should mention both size and model when both differ.
- **Same model, different server address** (e.g. the same open model served by another
  host): treated as the same model; only provider and model name count.
- **Offline development embedder**: recorded too (provider and size), so switching from
  it to a real model is detected.
- **Keyword-only or in-memory stores**: not affected (in-memory indexes are rebuilt on
  every start; keyword search doesn't store embeddings).
- **Model names differing only in letter case**: compared exactly as configured.

## Clarifications

### Session 2026-12-29

- Q: What happens with an existing index that has no recorded model? → A: Start with a
  warning that the model can't be verified, until the index is rebuilt (option B). Keeps
  startup check-only (ADR 0005) and breaks nothing on upgrade; indexes become verified
  at their next rebuild (e.g. when #32 switches embeddings).

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: When an index is created, the embedding provider and model that build it
  MUST be recorded with it.
- **FR-002**: At startup, if the recorded provider or model differs from the configured
  one, OpenRAG MUST refuse to use the index, with an error naming the recorded and
  configured models and the rebuild steps.
- **FR-003**: Matching provider and model MUST start normally; the check MUST NOT
  change the index or its data (startup stays check-only, ADR 0005).
- **FR-004**: Only provider and model name identify a model; server address, API key
  and batch size MUST NOT.
- **FR-005**: An index without a recorded model MUST still be used, with a warning at
  every start that its embedding model can't be verified and how to rebuild; startup MUST
  NOT add a record to it.
- **FR-006**: The documentation (README rebuild notes, ADR 0005's known-cost note)
  MUST describe the check and how to rebuild.
- **FR-007**: Automated tests MUST cover a same-size model change, a provider change, an
  unchanged model, a newly created index, and an index without a record, against the
  real database.

### Key Entities

- **Index model record**: the embedding provider and model an index was built with,
  stored with the index.
- **Configured embedder**: the provider and model in the current configuration.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: 100% of starts with a changed embedding model (same size) on an index
  built with a recorded model are refused, naming both models.
- **SC-002**: 0 false refusals when the configured model is unchanged.
- **SC-003**: The refusal message alone tells the operator how to rebuild.

## Assumptions

- Identity is `provider + model name` as configured (e.g. `openai / text-embedding-3-small`,
  `hash`); for the offline embedder the provider name suffices.
- Rebuilding means drop and re-sync, as for every other mismatch (ADR 0005); no in-place
  re-embedding.
