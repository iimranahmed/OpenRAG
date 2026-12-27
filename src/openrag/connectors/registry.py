"""Maps a SourceType to the connector class that handles it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from openrag.core.config import SourceConfig
from openrag.core.models import SourceType

_REGISTRY: dict[SourceType, type[Any]] = {}

T = TypeVar("T")


def register(source_type: SourceType) -> Callable[[type[T]], type[T]]:
    def decorator(cls: type[T]) -> type[T]:
        _REGISTRY[source_type] = cls
        return cls

    return decorator


def build_connector(config: SourceConfig) -> Any:
    try:
        cls = _REGISTRY[config.type]
    except KeyError:
        raise ValueError(f"No connector registered for source type '{config.type}'") from None
    return cls(config)
