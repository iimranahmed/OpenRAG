"""Recognising a model server's "no such model" reply (spec 014)."""

from __future__ import annotations

import httpx


def names_missing_model(response: httpx.Response, model: str) -> bool:
    """True for a 404 that says the model doesn't exist on the server.

    Ollama: ``model "llama3.1:8b" not found, try pulling it first``; OpenAI:
    ``{"error": {"code": "model_not_found", ...}}``. A 404 for anything else (a wrong
    path, say) is not a missing model.
    """
    if response.status_code != 404:
        return False
    text = response.text
    return (
        "model_not_found" in text
        or (model in text and "not found" in text)
        or (model in text and "does not exist" in text)
    )
