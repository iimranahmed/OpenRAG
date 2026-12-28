"""Build the configured language model (spec 003 FR-011)."""

from __future__ import annotations

from openrag.core.config import LLMConfig
from openrag.core.interfaces import LLM
from openrag.generation.llm_anthropic import AnthropicLLM
from openrag.generation.llm_openai import OpenAICompatibleLLM


def build_llm(config: LLMConfig) -> LLM:
    if config.provider == "openai":
        return OpenAICompatibleLLM(config)
    return AnthropicLLM(config)
