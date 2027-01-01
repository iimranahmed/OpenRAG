"""Spec 016 security review: an earlier indexed copy never keeps wider access than Jira
gives now. Each test syncs into a real (in-memory) store through ``ingest`` twice and
checks who can still find the text, so a withdrawal that never reaches the store fails.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fake_jira import TOKEN, FakeJira, group, user, user_actor
from jira_helpers import connector

from openrag.chunking.text import TextChunker
from openrag.connectors.jira import JiraConnector
from openrag.core.models import Principal
from openrag.indexing.memory import InMemoryKeywordStore
from openrag.worker.pipeline import SyncResult, ingest

SECRET = "initech acquisition target"


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIRA_TOKEN", TOKEN)


class Index:
    """One store that several syncs of one source write to, like the running service."""

    def __init__(self) -> None:
        self.store = InMemoryKeywordStore()
        self.cursor: str | None = None

    async def sync(self, conn: JiraConnector, *, full: bool = False) -> SyncResult:
        result = await ingest(conn, TextChunker(), [self.store], None if full else self.cursor)
        self.cursor = result.cursor
        return result

    async def finds(self, email: str, text: str = SECRET) -> bool:
        hits = await self.store.search(text, Principal(user_id=email), 50)
        return any(text in h.chunk.content for h in hits)


def team(site: FakeJira) -> None:
    for name in ("alice", "bob", "carol"):
        site.add_user(name, f"{name}@acme.test")
    site.add_group("everyone", "alice", "bob", "carol", "bot")


def later(issue: object) -> None:
    issue.updated += timedelta(hours=1)  # type: ignore[attr-defined]


# --- finding 1: a comment folded back into its issue withdraws its own document -------


async def test_comment_folded_into_a_narrowed_issue_is_withdrawn() -> None:
    """probe2: the issue moves to a level only alice holds; the comment (Devs) is now as
    visible as the issue, so it folds into the issue document. Its earlier separate
    document (alice and bob) must go, or bob keeps finding it."""
    site = FakeJira()
    team(site)
    site.add_project(
        "PAY",
        group("everyone"),
        roles={"10": ("Devs", [user_actor("alice"), user_actor("bob"), user_actor("bot")])},
        levels={"L1": ("Alice only", [user("alice"), user("bot")])},
    )
    issue = site.add_issue("PAY", "Acquisition", "plain")
    site.add_comment(
        issue, "alice", SECRET, visibility={"type": "role", "value": "Devs", "identifier": "10"}
    )
    index = Index()
    await index.sync(connector(site))
    assert await index.finds("bob@acme.test")

    issue.security = "L1"
    later(issue)
    await index.sync(connector(site))
    assert await index.finds("alice@acme.test")
    assert not await index.finds("bob@acme.test")


async def test_unreadable_issue_still_withdraws_its_comments() -> None:
    """When the issue document cannot be built, the comment withdrawals worked out for it
    must still be applied."""
    site = FakeJira()
    team(site)
    site.add_group("nobody")
    site.add_project(
        "PAY",
        group("everyone"),
        roles={"10": ("Devs", [user_actor("alice"), user_actor("bob"), user_actor("bot")])},
    )
    issue = site.add_issue("PAY", "Acquisition", "plain")
    comment = site.add_comment(
        issue, "alice", SECRET, visibility={"type": "role", "value": "Devs", "identifier": "10"}
    )
    index = Index()
    await index.sync(connector(site))
    assert await index.finds("bob@acme.test")

    comment.visibility = {"type": "group", "value": "nobody"}
    issue.extra["issuelinks"] = [1]  # makes the issue document unbuildable
    later(issue)
    conn = connector(site)
    await index.sync(conn)
    assert [s.reason for s in conn.skipped()] == ["unreadable"]
    assert not await index.finds("bob@acme.test")
    assert not await index.finds("alice@acme.test")
