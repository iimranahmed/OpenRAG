"""Errors from the embedding model, each with a message safe to show the caller."""

from __future__ import annotations


class EmbeddingUnavailable(Exception):
    """The embedding server is unreachable, too slow, lacks the model, or failed.

    ``str(error)`` names the cause and the fix; it never contains the text being embedded.
    The API answers 503 (spec 014).
    """
