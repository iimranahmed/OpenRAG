"""HTTP client for Atlassian Cloud REST APIs (spec 016, research R1, R2, R7).

One ``httpx.AsyncClient`` per sync: Basic auth with the account email and API token,
bounded retries for rate limits, server errors and network failures, and paging
helpers for both paging styles Atlassian uses. The token is only ever put in the
``Authorization`` header; no error message or log line contains it.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from types import TracebackType
from typing import Any

import httpx

log = logging.getLogger(__name__)

Params = Mapping[str, str | int | list[str]]


class AtlassianError(Exception):
    """Base class for errors talking to an Atlassian site."""


class HTTPStatusError(AtlassianError):
    """The site answered with a client error (4xx other than 429): not retried."""

    def __init__(self, status: int, path: str) -> None:
        self.status = status
        self.path = path
        super().__init__(f"HTTP {status} from {path}")


class RetriesExhausted(AtlassianError):
    """Rate limits, server errors or network failures outlasted every retry."""

    def __init__(self, attempts: int, status: int | None, cause: str) -> None:
        self.attempts = attempts
        self.status = status
        self.cause = cause
        super().__init__(f"gave up after {attempts} attempts ({cause})")


class AtlassianClient:
    max_attempts = 5
    max_backoff = 30.0

    def __init__(
        self,
        base_url: str,
        email: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout: float = 30.0,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            auth=httpx.BasicAuth(email, token),
            timeout=timeout,
            transport=transport,
            headers={"Accept": "application/json"},
        )
        self._sleep = sleep

    async def __aenter__(self) -> AtlassianClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    def _backoff(self, attempt: int, retry_after: str | None) -> float:
        if retry_after is not None:
            try:
                return min(max(float(retry_after), 0.0), 60.0)
            except ValueError:
                pass  # an HTTP date: fall back to our own back-off
        base: float = min(2.0**attempt, self.max_backoff)
        return base + random.uniform(0, 0.5)  # noqa: S311  (jitter, not security)

    async def get_json(self, path: str, params: Params | None = None) -> Any:
        """GET a JSON resource, retrying 429, 5xx and network errors (research R7)."""
        for attempt in range(self.max_attempts):
            last = attempt == self.max_attempts - 1
            try:
                response = await self._http.get(path, params=params)
            except httpx.TransportError as exc:
                cause = type(exc).__name__
                if last:
                    raise RetriesExhausted(self.max_attempts, None, cause) from None
                wait = self._backoff(attempt, None)
                log.warning("GET %s failed (%s); retrying in %.1fs", path, cause, wait)
                await self._sleep(wait)
                continue
            status = response.status_code
            if status == 429 or status >= 500:
                if last:
                    raise RetriesExhausted(self.max_attempts, status, f"HTTP {status}")
                wait = self._backoff(attempt, response.headers.get("Retry-After"))
                log.warning("GET %s returned %d; retrying in %.1fs", path, status, wait)
                await self._sleep(wait)
                continue
            if status >= 400:
                raise HTTPStatusError(status, path)
            return response.json()
        raise AssertionError("unreachable")  # pragma: no cover

    async def paginate_token(
        self, path: str, params: Params, items_key: str
    ) -> AsyncIterator[dict[str, Any]]:
        """Pages linked by ``nextPageToken`` (enhanced JQL search)."""
        token: str | None = None
        while True:
            page_params: dict[str, Any] = dict(params)
            if token is not None:
                page_params["nextPageToken"] = token
            page = await self.get_json(path, page_params)
            for item in page.get(items_key) or []:
                yield item
            token = page.get("nextPageToken")
            if not token or page.get("isLast"):
                return

    async def paginate_start_at(
        self, path: str, params: Params, items_key: str = "values", page_size: int = 50
    ) -> AsyncIterator[Any]:
        """Pages addressed by ``startAt``; stops on ``isLast``, ``total`` or an empty page."""
        start = 0
        while True:
            page = await self.get_json(path, {**params, "startAt": start, "maxResults": page_size})
            items = page.get(items_key) or []
            for item in items:
                yield item
            start += len(items)
            total = page.get("total")
            if (
                not items
                or page.get("isLast") is True
                or (page.get("isLast") is None and total is not None and start >= total)
            ):
                return
