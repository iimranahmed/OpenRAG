"""Configs for tests that build the API (spec 017 T008).

Since spec 017 the API refuses to start without an ``auth`` section; existing tests keep
identifying callers with the X-OpenRAG-* headers through dev mode.
"""

from typing import Any

from openrag.core.config import AuthConfig, OpenRAGConfig

DEV_AUTH_YAML = "auth: {mode: dev}\n"


def dev_config(**fields: Any) -> OpenRAGConfig:
    return OpenRAGConfig(auth=AuthConfig(mode="dev"), **fields)
