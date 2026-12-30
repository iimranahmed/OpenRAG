"""In-memory sync state, for indexes that don't survive a restart either (spec 006 R3)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime

from openrag.core.interfaces import SyncInProgress, SyncState


class InMemorySyncState:
    def __init__(self) -> None:
        self._states: dict[str, SyncState] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get(self, source: str) -> SyncState | None:
        return self._states.get(source)

    async def all(self) -> dict[str, SyncState]:
        return dict(self._states)

    async def save(self, state: SyncState) -> SyncState:
        saved = replace(state, synced_at=datetime.now(UTC))
        self._states[state.source] = saved
        return saved

    @asynccontextmanager
    async def lock(self, source: str) -> AsyncIterator[None]:
        lock = self._locks.setdefault(source, asyncio.Lock())
        if lock.locked():  # refuse rather than queue (spec assumption)
            raise SyncInProgress(source)
        async with lock:
            yield
