"""Helpers shared by the Jira connector tests (spec 016)."""

from __future__ import annotations

from typing import Any

from fake_jira import URL, FakeJira

from openrag.connectors import build_connector
from openrag.connectors.jira import JiraConnector
from openrag.core.config import SourceConfig
from openrag.core.models import Document, SourceType


async def no_sleep(seconds: float) -> None:
    return None


def jira_source(name: str = "jira", **options: Any) -> SourceConfig:
    return SourceConfig(
        type=SourceType.JIRA,
        name=name,
        options={"url": URL, "projects": ["PAY"], **options},
        auth={"type": "api_token", "email": "bot@acme.test", "secret_ref": "JIRA_TOKEN"},
    )


def connector(site: FakeJira, **options: Any) -> JiraConnector:
    conn = build_connector(jira_source(**options))
    assert isinstance(conn, JiraConnector)
    conn.transport = site.transport()
    conn.sleep = no_sleep
    return conn


async def sync(conn: JiraConnector, since: str | None = None) -> dict[str, Document]:
    return {d.id: d async for d in conn.fetch(since=since)}


def visible(docs: dict[str, Document]) -> dict[str, Document]:
    """The documents that are not withdrawals."""
    return {k: d for k, d in docs.items() if not d.metadata.get("withdrawn")}
