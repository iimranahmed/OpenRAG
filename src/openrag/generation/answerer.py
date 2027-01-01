"""Answer a question from the passages the caller may see (spec 003)."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Protocol

from openrag.core.config import PROMPT_ALLOWANCE_TOKENS, GenerationConfig, LLMConfig
from openrag.core.interfaces import LLM
from openrag.core.models import Answer, Principal, ScoredChunk, SourceType
from openrag.generation.citations import NO_ANSWER_MESSAGE, finalize
from openrag.generation.prompt import (
    SYSTEM_PROMPT,
    build_user_message,
    group_passages,
)

# A deliberately low estimate of characters per token (English is ~4 with Llama 3's
# tokenizer), so prompts built to the budget fit the window (spec 014 research R4).
CHARS_PER_TOKEN = 3


def passage_char_budget(generation: GenerationConfig, llm: LLMConfig) -> int:
    """Characters of passages that fit the model's window next to the rest of the prompt
    and the answer; never more than ``generation.max_context_chars``."""
    window = llm.context_tokens - llm.max_tokens - PROMPT_ALLOWANCE_TOKENS
    return min(generation.max_context_chars, window * CHARS_PER_TOKEN)


class Retriever(Protocol):
    async def search(
        self,
        query: str,
        principal: Principal,
        top_k: int,
        sources: Sequence[str] | None = None,
    ) -> list[ScoredChunk]: ...


class Answerer:
    def __init__(
        self,
        retriever: Retriever,
        llm: LLM,
        source_types: Mapping[str, SourceType],
        config: GenerationConfig,
        candidates: int = 50,
        context_chars: int | None = None,
    ) -> None:
        """``context_chars`` caps the passages' characters (see ``passage_char_budget``);
        by default ``config.max_context_chars``."""
        self.retriever = retriever
        self.llm = llm
        self.source_types = dict(source_types)
        self.config = config
        self.candidates = max(candidates, config.max_passages)
        self.context_chars = context_chars or config.max_context_chars

    def _select(self, hits: Sequence[ScoredChunk]) -> list[ScoredChunk]:
        """Most relevant first, within the passage-count and character budgets (FR-009)."""
        chosen: list[ScoredChunk] = []
        used = 0
        for hit in hits:
            if len(chosen) >= self.config.max_passages:
                break
            size = len(hit.chunk.content)
            if chosen and used + size > self.context_chars:
                break
            chosen.append(hit)
            used += size
        return chosen

    async def answer(
        self, question: str, principal: Principal, sources: Sequence[str] | None = None
    ) -> Answer:
        """`sources` must already be validated against configured names (the API does)."""
        started = time.perf_counter()
        # Retrieval runs as the caller, so only passages they may see come back (ADR 0002);
        # nothing else is ever put in the prompt (spec 003 FR-003).
        # The source filter runs in the store query too (review of #31), so a small source
        # isn't crowded out of the candidates by a big one.
        hits = await self.retriever.search(question, principal, self.candidates, sources)
        documents = group_passages(self._select(hits), self.source_types)
        if not documents:  # nothing the caller may see: say so, don't ask the model (FR-007)
            return Answer(
                answer=NO_ANSWER_MESSAGE,
                citations=[],
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        reply = await self.llm.complete(SYSTEM_PROMPT, build_user_message(question, documents))
        text, citations = finalize(reply, documents)
        return Answer(
            answer=text,
            citations=citations,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
