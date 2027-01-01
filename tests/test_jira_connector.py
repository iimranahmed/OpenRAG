"""Spec 016: the Jira connector: documents, fetching, cursor, errors, secrets."""

from __future__ import annotations

import pytest
from fake_jira import TOKEN, URL, FakeJira, group
from jira_helpers import connector, sync

from openrag.core.models import SourceType


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIRA_TOKEN", TOKEN)


def payments_site() -> FakeJira:
    site = FakeJira()
    site.add_user("alice", "alice@acme.test", "Alice")
    site.add_user("bob", "bob@acme.test", "Bob")
    site.add_group("payments", "alice")
    site.add_project("PAY", group("payments"))
    return site


# --- US1: issues become documents (T017, T018) ------------------------------------


async def test_an_issue_becomes_a_document() -> None:
    site = payments_site()
    issue = site.add_issue(
        "PAY",
        "Gateway timeouts",
        "Retry with exponential backoff.\nSee the runbook.",
        reporter="alice",
        assignee="bob",
        extra={
            "labels": ["payments", "incident"],
            "components": [{"name": "gateway"}],
            "issuelinks": [
                {
                    "type": {"name": "Blocks"},
                    "outwardIssue": {"key": "PAY-9", "fields": {"summary": "secret"}},
                },
                {"type": {"name": "Relates"}, "inwardIssue": {"key": "CORE-3"}},
            ],
            "parent": {"key": "PAY-100"},
            "subtasks": [{"key": "PAY-101"}],
            "attachment": [{"filename": "trace.log"}],
        },
    )
    for n in range(3):  # more than the fake embeds, so the rest is paged
        site.add_comment(issue, "bob", f"comment number {n}")
    docs = await sync(connector(site))
    doc = docs[f"jira:{issue.id}"]
    assert doc.title == "PAY-1: Gateway timeouts"
    assert doc.url == f"{URL}/browse/PAY-1"
    assert doc.source == SourceType.JIRA and doc.source_name == "jira"
    assert "Retry with exponential backoff." in doc.content and "See the runbook." in doc.content
    assert all(f"comment number {n}" in doc.content for n in range(3))
    assert "Comment by Bob" in doc.content
    assert "Reporter: Alice" in doc.content and "Assignee: Bob" in doc.content
    assert "secret" not in doc.content  # linked issues' text is not copied
    assert doc.metadata["key"] == "PAY-1" and doc.metadata["project"] == "PAY"
    assert doc.metadata["labels"] == ["payments", "incident"]
    assert doc.metadata["components"] == ["gateway"]
    assert doc.metadata["links"] == [
        {"type": "Blocks", "direction": "outward", "key": "PAY-9"},
        {"type": "Relates", "direction": "inward", "key": "CORE-3"},
    ]
    assert doc.metadata["parent"] == "PAY-100" and doc.metadata["subtasks"] == ["PAY-101"]
    assert doc.metadata["attachments"] == ["trace.log"]
    assert "alice@acme.test" not in doc.content + str(doc.metadata)  # no emails leak
    assert doc.updated_at == issue.updated
    assert doc.acl.groups == {"payments"} and not doc.acl.public


async def test_every_search_page_is_read() -> None:
    site = payments_site()
    for n in range(5):
        site.add_issue("PAY", f"issue {n}")
    docs = await sync(connector(site))
    assert len(docs) == 5
    assert len(site.calls("/rest/api/3/search/jql")) == 3


async def test_several_projects_in_one_source() -> None:
    site = payments_site()
    site.add_project("CORE", group("payments"))
    site.add_issue("PAY", "a")
    site.add_issue("CORE", "b")
    docs = await sync(connector(site, projects=["PAY", "CORE"]))
    assert sorted(d.metadata["key"] for d in docs.values()) == ["CORE-1", "PAY-1"]


async def test_an_empty_project_is_not_an_error() -> None:
    conn = connector(payments_site())
    assert await sync(conn) == {}
    assert conn.skipped() == []
    assert conn.cursor() is not None


async def test_issue_without_description_or_people() -> None:
    site = payments_site()
    site.add_issue("PAY", "Bare")
    doc = next(iter((await sync(connector(site))).values()))
    assert doc.title == "PAY-1: Bare" and "Reporter: -" in doc.content
