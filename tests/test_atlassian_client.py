"""Spec 016 (T005): the shared Atlassian HTTP client: auth, paging, retries, no leaks."""

from __future__ import annotations

import base64
import logging

import httpx
import pytest

from openrag.connectors.atlassian.client import (
    AtlassianClient,
    HTTPStatusError,
    RetriesExhausted,
)

TOKEN = "tok-very-secret"


class Recorder:
    def __init__(self, *replies: httpx.Response | Exception) -> None:
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class Sleeps(list[float]):
    async def __call__(self, seconds: float) -> None:
        self.append(seconds)


def client(handler: Recorder, sleeps: Sleeps | None = None) -> AtlassianClient:
    return AtlassianClient(
        "https://acme.atlassian.net",
        "bot@acme.test",
        TOKEN,
        transport=httpx.MockTransport(handler),
        sleep=sleeps if sleeps is not None else Sleeps(),
    )


async def test_basic_auth_from_email_and_token() -> None:
    rec = Recorder(httpx.Response(200, json={"ok": True}))
    async with client(rec) as c:
        assert await c.get_json("/rest/api/3/myself") == {"ok": True}
    expected = base64.b64encode(f"bot@acme.test:{TOKEN}".encode()).decode()
    assert rec.requests[0].headers["authorization"] == f"Basic {expected}"
    assert str(rec.requests[0].url) == "https://acme.atlassian.net/rest/api/3/myself"


async def test_token_paging_follows_next_page_token() -> None:
    rec = Recorder(
        httpx.Response(200, json={"issues": [{"id": "1"}, {"id": "2"}], "nextPageToken": "t2"}),
        httpx.Response(200, json={"issues": [{"id": "3"}], "isLast": True}),
    )
    async with client(rec) as c:
        items = [i async for i in c.paginate_token("/search", {"jql": "x"}, "issues")]
    assert [i["id"] for i in items] == ["1", "2", "3"]
    assert "nextPageToken" not in rec.requests[0].url.params
    assert rec.requests[1].url.params["nextPageToken"] == "t2"
    assert rec.requests[1].url.params["jql"] == "x"


async def test_start_at_paging_until_last_page() -> None:
    rec = Recorder(
        httpx.Response(200, json={"values": [1, 2], "startAt": 0, "total": 3, "isLast": False}),
        httpx.Response(200, json={"values": [3], "startAt": 2, "total": 3, "isLast": True}),
    )
    async with client(rec) as c:
        items = [i async for i in c.paginate_start_at("/members", {"g": "x"}, page_size=2)]
    assert items == [1, 2, 3]
    assert rec.requests[1].url.params["startAt"] == "2"


async def test_start_at_paging_uses_total_when_is_last_is_absent() -> None:
    rec = Recorder(
        httpx.Response(200, json={"comments": [1, 2], "startAt": 0, "total": 3}),
        httpx.Response(200, json={"comments": [3], "startAt": 2, "total": 3}),
    )
    async with client(rec) as c:
        items = [i async for i in c.paginate_start_at("/c", {}, items_key="comments", page_size=2)]
    assert items == [1, 2, 3]


async def test_rate_limit_honours_retry_after_then_succeeds() -> None:
    sleeps = Sleeps()
    rec = Recorder(
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(503),
        httpx.Response(200, json={"ok": 1}),
    )
    async with client(rec, sleeps) as c:
        assert await c.get_json("/x") == {"ok": 1}
    assert sleeps[0] == 7
    assert 1 <= sleeps[1] <= 3  # exponential back-off with jitter for the 503
    assert len(rec.requests) == 3


async def test_retries_are_bounded_and_say_why() -> None:
    sleeps = Sleeps()
    rec = Recorder(*[httpx.Response(502) for _ in range(5)])
    async with client(rec, sleeps) as c:
        with pytest.raises(RetriesExhausted) as exc:
            await c.get_json("/x")
    assert exc.value.attempts == 5 and exc.value.status == 502
    assert len(rec.requests) == 5 and len(sleeps) == 4
    assert all(s <= 30.5 for s in sleeps)


async def test_transport_errors_are_retried_then_reported() -> None:
    rec = Recorder(*[httpx.ConnectError("boom") for _ in range(5)])
    async with client(rec) as c:
        with pytest.raises(RetriesExhausted) as exc:
            await c.get_json("/x")
    assert exc.value.status is None and exc.value.cause == "ConnectError"


async def test_client_errors_are_not_retried() -> None:
    rec = Recorder(httpx.Response(404, json={"errorMessages": ["no"]}))
    async with client(rec) as c:
        with pytest.raises(HTTPStatusError) as exc:
            await c.get_json("/rest/api/3/project/NOPE")
    assert exc.value.status == 404 and exc.value.path == "/rest/api/3/project/NOPE"
    assert len(rec.requests) == 1


async def test_token_never_appears_in_errors_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    rec = Recorder(httpx.Response(401), *[httpx.Response(500) for _ in range(5)])
    async with client(rec) as c:
        with pytest.raises(HTTPStatusError) as first:
            await c.get_json("/a")
        with pytest.raises(RetriesExhausted) as second:
            await c.get_json("/b")
    texts = [str(first.value), repr(first.value), str(second.value), caplog.text]
    encoded = base64.b64encode(f"bot@acme.test:{TOKEN}".encode()).decode()
    assert not any(TOKEN in t or encoded in t for t in texts)
