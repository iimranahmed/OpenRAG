"""Errors from answer generation, each with a message safe to show the caller."""

from __future__ import annotations


class GenerationError(Exception):
    """Base class; ``str(error)`` is the user-facing message."""


class LLMNotConfigured(GenerationError):
    """No credentials, or the provider rejected them."""


class LLMTimeout(GenerationError):
    """The provider didn't answer in time."""


class LLMUnavailable(GenerationError):
    """The provider is busy (status 503) or failed / unreachable (status 502)."""

    def __init__(self, message: str, *, busy: bool = False) -> None:
        super().__init__(message)
        self.status = 503 if busy else 502


class LLMIncomplete(GenerationError):
    """The model stopped before finishing (length limit) or returned nothing (502)."""


class LLMRefused(GenerationError):
    """The model declined to answer (after any fallbacks)."""
