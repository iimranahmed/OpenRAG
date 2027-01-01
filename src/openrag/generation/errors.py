"""Errors from answer generation, each with a message safe to show the caller."""

from __future__ import annotations


class GenerationError(Exception):
    """Base class; ``str(error)`` is the user-facing message."""


class LLMNotConfigured(GenerationError):
    """No credentials, or the provider rejected them."""


class LLMTimeout(GenerationError):
    """The provider didn't answer in time."""


class LLMUnavailable(GenerationError):
    """The provider is busy or unreachable (status 503) or failed (status 502)."""

    def __init__(self, message: str, *, busy: bool = False, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status if status is not None else (503 if busy else 502)


class LLMModelMissing(GenerationError):
    """The server doesn't have the configured model, e.g. not pulled into Ollama (503)."""


class LLMContextTruncated(GenerationError):
    """The server cut the prompt to fit a smaller context window than configured (502)."""


class LLMIncomplete(GenerationError):
    """The model stopped before finishing (length limit) or returned nothing (502)."""


class LLMRefused(GenerationError):
    """The model declined to answer (after any fallbacks)."""
