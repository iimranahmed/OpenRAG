"""Embedding model adapters."""

from openrag.embeddings.errors import EmbeddingUnavailable
from openrag.embeddings.hashing import HashEmbedder
from openrag.embeddings.openai_compat import OpenAICompatibleEmbedder

__all__ = ["EmbeddingUnavailable", "HashEmbedder", "OpenAICompatibleEmbedder"]
