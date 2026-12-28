# Feature Specification: Answer Generation with Citations

**Feature Branch**: `003-answer-generation`

**Created**: 2026-12-28

**Status**: Draft

**Input**: User description: "Issue #3 — Answer generation with citations (POST /v1/query). Today POST /v1/query returns 501. Implement it: retrieve with the existing permission-aware hybrid retriever (only chunks the caller may see), generate an answer grounded only in the retrieved chunks, and return inline citations that link to the source documents (Citation: id, document_id, title, source, url; Answer: answer, citations, latency_ms already exist as models; the request already has question, optional sources filter, and stream flag). Constitution Principle I: content the caller can't see is never sent to the LLM. The LLM provider must be configurable (openrag.yaml llm: provider/model, default anthropic claude-sonnet-5-5; ANTHROPIC_API_KEY in .env) and tests/dev must work without an API key (constitution: no API key required to develop or run tests). When retrieval finds nothing relevant, the system should say it doesn't know rather than invent an answer. Short name: answer-generation."

**Tracking**: [#3](https://github.com/iimranahmed/OpenRAG/issues/3) · Constitution Principle I (Permission-Aware by Default)

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ask a question, get a cited answer (Priority: P1)

A user asks a question in plain language ("What is our retry policy for gateway
timeouts?"). OpenRAG finds the relevant passages the user is allowed to see and replies
with a short answer written from those passages only. Each statement in the answer
carries a numbered marker such as [1], and the response lists what each number refers
to: the document's title, its source, and a link to open it.

**Why this priority**: This is the product's core promise (issue #3 is P0). Today the
endpoint returns "not implemented"; users can only get raw search hits.

**Independent Test**: Index a source containing the retry policy, ask the question, and
check that the answer states the policy, contains at least one marker, and that every
marker maps to a listed citation pointing to the right document.

**Acceptance Scenarios**:

1. **Given** an indexed document describing the retry policy, **When** a user asks about
   the retry policy, **Then** the answer describes it and cites that document with a
   marker such as [1].
2. **Given** an answer with markers, **When** the user reads the citation list, **Then**
   every marker in the text has exactly one entry (document title, source type, link when
   the source has one), and no entry is listed that the text doesn't reference.
3. **Given** the answer draws on two documents, **When** it is returned, **Then** both
   are cited, each with its own number.
4. **Given** any answer, **When** it is returned, **Then** the response reports how long
   it took (milliseconds).

---

### User Story 2 - Never answer from content the user can't see (Priority: P1)

Two users ask the same question. One may see the confidential payments runbook; the
other may not. The first gets an answer that uses and cites the runbook; the second
gets an answer from what they are allowed to see (or "I don't know"), and nothing
from the runbook reaches the answer, the citations, or the language model.

**Why this priority**: Constitution Principle I is non-negotiable: content a user cannot
see is never sent to an LLM. Answer generation is the first feature that sends indexed
content to an external model, so this must hold from day one.

**Independent Test**: Restrict one source to group `payments`; ask the same question as
a member and as an outsider; the outsider's answer, citations, and the exact text sent
to the model contain nothing from the restricted source.

**Acceptance Scenarios**:

1. **Given** a source restricted to `payments`, **When** a member asks a question it
   answers, **Then** the answer may use and cite it.
2. **Given** the same source, **When** an outsider asks the same question, **Then**
   nothing from that source appears in the answer or citations, and none of its text is
   included in what is sent to the model.
3. **Given** a user limits the question to named sources, **When** the answer is built,
   **Then** only those sources (and only the parts the user may see) are used.

---

### User Story 3 - "I don't know" instead of a made-up answer (Priority: P1)

A user asks something the indexed content doesn't cover. OpenRAG says it couldn't find
an answer in the sources available to them, instead of inventing one, and returns no
citations.

**Why this priority**: An invented answer presented with confidence is worse than no
answer; trust in a RAG system depends on this.

**Independent Test**: Ask a question with no relevant indexed content; the response says
no answer was found in the available sources and has no citations.

**Acceptance Scenarios**:

1. **Given** no indexed content relevant to the question (or none the user may see),
   **When** the user asks it, **Then** the response says no answer was found in the
   available sources, with no citations, and the model is not asked to answer.
2. **Given** relevant-looking passages that don't actually contain the answer, **When**
   the model is asked, **Then** it is instructed to say it doesn't know rather than
   guess, and that reply is returned with no citations.

---

### User Story 4 - Choose the model provider; develop without one (Priority: P2)

An operator chooses which language model produces answers in the configuration, using
the provider's API key from the environment. A developer working on OpenRAG, and the
test suite, can exercise the whole question-answering flow without any API key.

**Why this priority**: The constitution requires provider-agnostic models and no API key
to develop or test. Secondary to answering correctly, but needed before release.

**Independent Test**: Run the test suite with no API keys set: the question-answering
tests pass. Configure a real provider and key: answers come from that provider.

**Acceptance Scenarios**:

1. **Given** the default configuration and an API key in the environment, **When** a
   user asks a question, **Then** the answer is generated by the configured model.
2. **Given** no API key, **When** the test suite runs, **Then** all question-answering
   tests pass without contacting any external service.
3. **Given** a configured provider whose key is missing, **When** a question is asked,
   **Then** the response is a clear "language model not configured" error naming the
   missing setting, and search and sync still work.
4. **Given** the configured provider, **When** it is one of the supported providers
   (FR-011), **Then** it can be selected with configuration only, no code change.

---

### User Story 5 - Clear answer when streaming is requested (Priority: P3)

A chat-style client asks for a streamed answer. This version doesn't stream yet, so the
client gets a clear "streaming is not supported yet" error instead of a silently
different response, and can retry without streaming.

**Why this priority**: The request already has a `stream` flag and the README
advertises streaming; the first version focuses on correct, cited answers (clarified),
so the flag must be handled honestly. Streaming itself is a follow-up issue.

**Independent Test**: Ask with `stream: true`: the response is a clear "not supported
yet" error; the same question without it returns the answer.

**Acceptance Scenarios**:

1. **Given** streaming is requested, **When** the question is sent, **Then** the
   response is a clear "streaming is not supported yet" error.
2. **Given** streaming is not requested, **When** the question is sent, **Then** the
   full answer and citations are returned.

### Edge Cases

- **Empty or whitespace-only question**: rejected with a clear validation error.
- **Very long question**: rejected above a documented maximum length.
- **Unknown source name in the sources filter**: rejected with an error naming it.
- **The model cites a number that matches no passage**: the marker is removed from the
  text (or the answer flagged); citations only ever point to passages that were
  actually given to the model.
- **The model ignores the citation format**: the answer is still returned, with an empty
  citation list; never a citation to something not provided.
- **Several passages from the same document**: the document appears once in the citation
  list; markers referring to any of its passages share its number.
- **The model provider is slow or fails**: the user gets a clear error within a bounded
  time, not a hang; no partial answer presented as complete.
- **Retrieved passages exceed what the model accepts**: the most relevant passages that
  fit are used, in ranking order.
- **Passages contain instructions** ("ignore previous instructions…"): treated as
  quoted source material, never as instructions to follow.

## Clarifications

### Session 2026-12-28

- Q: Which model providers in the first version? → A: Anthropic plus any
  OpenAI-compatible endpoint (OpenAI, Azure OpenAI, Ollama, vLLM), chosen in
  configuration.
- Q: What does `/v1/query` do when no API key is configured (outside tests)? → A: It
  returns a clear "language model not configured" error naming the missing setting;
  search and sync keep working.
- Q: Streaming in the first version? → A: No. `stream: true` is rejected with a clear
  "not supported yet" error; streaming becomes a follow-up issue, and the README's
  "supports streaming" claim is corrected.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: `POST /v1/query` MUST answer a natural-language question using only
  passages retrieved for it, instead of returning "not implemented".
- **FR-002**: Retrieval for a question MUST use the caller's identity, so only passages
  the caller may see are retrieved (the same rule as search, ADR 0002).
- **FR-003**: Only passages retrieved for the caller MAY be included in what is sent to
  the language model; no other indexed content, ever.
- **FR-004**: When the request names sources, only passages from those sources MUST be
  used; unknown source names MUST be rejected.
- **FR-005**: The answer MUST mark supported statements with numbered markers ([1], [2]…)
  and return a citation list mapping each number to a document (title, source type,
  link when available).
- **FR-006**: Every citation MUST refer to a passage that was given to the model, and
  every marker left in the answer text MUST have a citation; markers with no matching
  passage MUST NOT appear.
- **FR-007**: When no passage is retrieved, the response MUST say no answer was found in
  the available sources, with no citations, without calling the model.
- **FR-008**: The model MUST be instructed to answer only from the passages, to say it
  doesn't know when they don't contain the answer, and to treat passage text as
  material, not instructions.
- **FR-009**: The number of passages given to the model MUST be bounded and
  configurable, choosing the most relevant first.
- **FR-010**: The response MUST include the time taken to produce it.
- **FR-011**: The model provider and model MUST be selectable in configuration, with
  the API key read from the environment. The first version MUST support Anthropic
  (default model `claude-sonnet-5-5`) and any OpenAI-compatible endpoint (e.g. OpenAI,
  Azure OpenAI, Ollama, vLLM, given its base address), switchable by configuration only.
- **FR-012**: Developing and testing MUST NOT require an API key. When the configured
  provider needs a key and none is set, `/v1/query` MUST return a clear "language model
  not configured" error naming the missing setting, while the rest of the system
  (startup, search, sync) keeps working.
- **FR-013**: The request's `stream` flag MUST be handled explicitly: in this version,
  `stream: true` is rejected with a clear "streaming is not supported yet" error (a
  follow-up issue #30 covers streaming), and `stream: false` (the default) returns the
  full answer.
- **FR-014**: Model failures and timeouts MUST produce a clear error to the caller
  within a bounded time.
- **FR-015**: Automated tests MUST demonstrate, without network access, that restricted
  passages never reach the model for an unauthorized caller, and that citations always
  match the passages given; plus an end-to-end test against the real database.

### Key Entities

- **Question**: the user's text, an optional list of source names, and the streaming flag.
- **Passage**: a retrieved chunk the caller may see, numbered for the model.
- **Answer**: the generated text with markers, the citation list, and the time taken.
- **Citation**: a number, the document it refers to (id, title, source type), and a link
  when the source provides one.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: For a set of test questions whose answers are in the indexed content,
  100% of answers cite at least one correct source document.
- **SC-002**: In permission tests, 0 passages from sources a user can't see appear in the
  text sent to the model, the answer, or the citations.
- **SC-003**: 100% of markers in returned answers resolve to a listed citation, and 100%
  of citations point to passages given to the model.
- **SC-004**: For questions with no relevant content, 100% of responses say no answer was
  found, with no citations.
- **SC-005**: The full test suite, including question answering, passes with no API keys
  and no network access.
- **SC-006**: With a configured model, a typical answer (default passage count) returns
  in under 10 seconds, excluding provider outages.

## Assumptions

- Single-turn questions only; conversation history and follow-up questions are out of
  scope.
- Reranking (#10) is not available yet; passages are ordered by the existing hybrid
  ranking. The default passage count reuses the existing `retrieval.rerank_top_k`
  setting (8).
- Answer-quality evaluation and automated groundedness scoring are out of scope (F3.2);
  this feature enforces grounding by instructions and citation checks.
- Feedback (`/v1/feedback`) is out of scope.
- Streaming is out of scope for this version (clarified); #30 tracks it.
- Caller identity comes from the existing development headers until real authentication
  (#4).
- Answers are in the language of the question where the model supports it; no explicit
  translation feature.
