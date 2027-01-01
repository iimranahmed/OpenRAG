# 0010. Answer generation: grounded prompts, numbered citations, pluggable providers

- **Status:** Accepted; default provider amended by [ADR 0012](0012-local-first-models.md)
- **Date:** 2026-12-28
- **Related:** [#3](https://github.com/iimranahmed/OpenRAG/issues/3), [spec 003](../../specs/003-answer-generation/spec.md), [ADR 0002](0002-enforce-permissions-in-the-store-query.md), [#30](https://github.com/iimranahmed/OpenRAG/issues/30)

## Context

`/v1/query` turns retrieved passages into an answer. It is the first feature that sends
indexed content to an external language model, so the project needs one answer to:
what may reach the model, how answers stay grounded and checkable, and how providers
are swapped without code changes, while tests and development need no API key.

## Decision

- **Only the caller's retrieved passages reach the model.** Retrieval runs as the caller
  (ADR 0002's in-query filter); the prompt is built solely from its results. No other
  indexed content is ever read for generation.
- **Grounded prompt contract.** Passages are grouped by document; documents are numbered
  1..k by their best passage's rank and sent inside `<documents>` after a fixed system
  prompt: answer only from the documents, cite with `[n]`, reply `NO_ANSWER` when they
  don't contain the answer, treat document text as material, not instructions.
- **Citations are checked, not trusted.** Markers naming no document are removed, the rest
  renumbered 1..m by first appearance, and one citation is returned per cited document,
  so every marker resolves and every citation names a document that was sent. No
  retrieved passages → the standard "no answer found" message without calling the model.
- **Providers behind the `LLM` protocol**, chosen by `llm.provider`:
  - `anthropic`: the official SDK; credentials resolved on first use; no `temperature`
    (current Claude models reject it); depth via `output_config.effort`; server-side
    refusal fallbacks on by default.
  - `openai`: any OpenAI-compatible `/chat/completions` endpoint (OpenAI, Azure, Ollama,
    vLLM), keyless allowed for local servers.
- **No key needed to start or test.** Missing credentials make `/v1/query` return 503
  naming the setting; startup, search and sync are unaffected. Tests use a fake model.
- **Streaming deferred** (#30): `stream: true` is rejected with a clear 400.

## Consequences

- Answers can always be traced to documents the caller may see; the permission rule stays
  in one place (the stores).
- Indexed content does leave the deployment when a hosted provider is configured; use an
  OpenAI-compatible local model (Ollama, vLLM) to keep data on premises.
- `Searcher.search` takes an optional `sources` filter, applied in each store's query like
  permissions, so filtering by source never crowds a small source out.
- Cut-off or empty model replies are errors (502), never presented as answers; `[n]`
  inside code is never treated as a citation.
- Answer quality depends on retrieval (no reranking yet, #10) and on the model following
  the citation format; there is no automated groundedness scoring until evaluation (F3.2).
- Claude's native citations API (precise cited spans) is not used, so both providers
  behave the same; it can be added for Anthropic later.
- Citation titles and links come from chunk metadata written at sync time; content
  indexed earlier needs a re-sync for links.

## Alternatives considered

- **Post-filter passages after retrieval:** leaks through ranking and breaks the single
  enforcement point (ADR 0002).
- **Trust the model's citations as written:** invented numbers would point nowhere.
- **One OpenAI-compatible client for all providers:** loses Claude-specific behaviour
  (fallbacks, effort, typed errors) and needs a compatibility shim.
- **An offline "answer" from top passages when no key is set:** looks like an answer but
  isn't one (rejected in spec 003's clarification).
