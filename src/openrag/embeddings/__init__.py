"""Embedding model adapters."""

from openrag.embeddings.hashing import HashEmbedder
from openrag.embeddings.openai_compat import OpenAICompatibleEmbedder

__all__ = ["HashEmbedder", "OpenAICompatibleEmbedder"]
