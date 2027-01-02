"""Spec 016: Jira permissions mirrored into ACLs. Hidden content must stay hidden."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from conftest import FakeLLM
from fake_jira import (
    TOKEN,
    FakeJira,
    anyone,
    app_role,
    group,
    group_actor,
    holder,
    logged_in,
    role,
    user,
    user_actor,
)
from fastapi.testclient import TestClient
from jira_helpers import connector, jira_source, no_sleep, sync, visible

from openrag.api.app import create_app
from openrag.connectors.jira import JiraConnector
from openrag.core.config import OpenRAGConfig
from openrag.core.models import ACL, DocumentSelector

SECRET = "Quarterly ledger reconciliation for the payments vault."
OPEN = "The team lunch menu changes every Friday."


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIRA_TOKEN", TOKEN)


def people(site: FakeJira) -> None:
    site.add_user("alice", "alice@acme.test")
    site.add_user("bob", "bob@acme.test")
    site.add_user("carol", "carol@acme.test")
    site.add_user("dave", "dave@acme.test")
    site.add_user("ghost", None)
    site.add_user("lead", "lead@acme.test")
    site.add_group("payments", "alice", "carol")
    site.add_group("security", "carol", "dave")


# --- US1: project browse grants (T019) --------------------------------------------


@pytest.mark.parametrize(
    ("grants", "issue", "expected"),
    [
        ([group("payments")], {}, ACL(groups={"payments"})),
        ([user("bob")], {}, ACL(users={"bob@acme.test"})),
        ([anyone()], {}, ACL(public=True)),
        ([logged_in()], {}, ACL(groups={"staff"})),
        ([role("10001")], {}, ACL(users={"dave@acme.test"}, groups={"payments"})),
        ([holder("projectLead")], {}, ACL(users={"lead@acme.test"})),
        (
            [holder("reporter"), holder("assignee")],
            {"reporter": "bob", "assignee": "carol"},
            ACL(users={"bob@acme.test", "carol@acme.test"}),
        ),
        (
            [holder("userCustomField", "customfield_7")],
            {"extra": {"customfield_7": [{"accountId": "dave"}]}},
            ACL(users={"dave@acme.test"}),
        ),
        (
            [holder("groupCustomField", "customfield_8")],
            {"extra": {"customfield_8": {"name": "security"}}},
            ACL(groups={"security"}),
        ),
        ([user("ghost"), group("payments")], {}, ACL(groups={"payments"})),
    ],
)
async def test_browse_grants_become_the_issue_acl(
    grants: list[dict[str, Any]], issue: dict[str, Any], expected: ACL
) -> None:
    site = FakeJira()
    people(site)
    site.add_project(
        "PAY",
        *grants,
        lead="lead",
        roles={"10001": ("Developers", [user_actor("dave"), group_actor("payments")])},
    )
    site.add_issue("PAY", "x", **issue)
    conn = connector(site, logged_in_group="staff")
    (doc,) = (await sync(conn)).values()
    assert doc.acl == expected
    assert conn.skipped() == []


async def test_unresolved_project_grant_skips_that_project_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    site = FakeJira()
    people(site)
    site.add_project("PAY", group("payments"))
    site.add_project("OPS", group("payments"), app_role("jira-software"))
    site.add_issue("PAY", "fine")
    site.add_issue("OPS", "held back")
    conn = connector(site, projects=["PAY", "OPS"])
    docs = visible(await sync(conn))
    assert [d.metadata["key"] for d in docs.values()] == ["PAY-1"]
    assert [(s.path, s.reason) for s in conn.skipped()] == [("OPS", "permission_unresolved")]
    assert "applicationRole jira-software" in caplog.text


async def test_logged_in_grant_without_the_setting_fails_closed() -> None:
    site = FakeJira()
    people(site)
    site.add_project("PAY", logged_in())
    site.add_issue("PAY", "x")
    conn = connector(site)  # no logged_in_group
    assert visible(await sync(conn)) == {}
    assert [s.path for s in conn.skipped()] == ["PAY"]


async def test_a_project_that_becomes_unresolvable_is_withdrawn() -> None:
    """FR-009a: copies indexed earlier must not keep their old, wider access."""
    site = FakeJira()
    people(site)
    project = site.add_project("PAY", anyone())
    issue = site.add_issue("PAY", "was public")
    first = await sync(connector(site))
    assert first[f"jira:{issue.id}"].acl.public
    project.grants = [app_role("jira-core")]
    again = await sync(connector(site))
    assert f"jira:{issue.id}" not in again  # withdrawn from the stores, not re-listed
    doc = again["jira:project/PAY"]
    assert doc.metadata == {"withdrawn": True} and doc.content == ""
    assert doc.acl == ACL()
    assert doc.replaces == DocumentSelector(
        source_name="jira", id_prefix="jira:", metadata={"project": "PAY"}
    )


async def test_an_issue_no_one_can_see_is_withdrawn_not_reported() -> None:
    site = FakeJira()
    people(site)
    site.add_project("PAY", holder("assignee"))
    issue = site.add_issue("PAY", "unassigned")
    conn = connector(site)
    docs = await sync(conn)
    assert docs[f"jira:{issue.id}"].metadata == {"withdrawn": True}
    assert conn.skipped() == []


async def test_hidden_emails_are_dropped_and_counted(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    site = FakeJira()
    people(site)
    site.add_project("PAY", user("ghost"), user("bob"))
    site.add_issue("PAY", "x")
    (doc,) = (await sync(connector(site))).values()
    assert doc.acl.users == {"bob@acme.test"}
    assert "1 accounts have no visible email" in caplog.text


# --- US1: through the API, memory stores (T020) -----------------------------------


def app_with(
    site: FakeJira, monkeypatch: pytest.MonkeyPatch, llm: FakeLLM | None = None
) -> TestClient:
    monkeypatch.setattr(JiraConnector, "transport", site.transport())
    monkeypatch.setattr(JiraConnector, "sleep", staticmethod(no_sleep))
    config = OpenRAGConfig(
        sources=[jira_source("jira", projects=["PAY", "LUNCH"], logged_in_group="staff")]
    )
    return TestClient(create_app(config, llm=llm))  # type: ignore[arg-type]


def two_projects() -> FakeJira:
    site = FakeJira()
    people(site)
    site.add_project("PAY", group("payments"))
    site.add_project("LUNCH", logged_in())
    site.add_issue("PAY", "Ledger", SECRET)
    site.add_issue("LUNCH", "Menu", OPEN)
    return site


def search(c: TestClient, who: str, groups: str = "") -> str:
    headers = {"X-OpenRAG-User": who, "X-OpenRAG-Groups": groups}
    hits = c.post(
        "/v1/search",
        json={"query": "ledger reconciliation lunch menu", "top_k": 20},
        headers=headers,
    )
    return " ".join(h["chunk"]["content"] for h in hits.json())


def test_outsider_never_sees_restricted_issues_through_the_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = FakeLLM("See [1].")
    with app_with(two_projects(), monkeypatch, llm) as c:
        assert c.post("/v1/sources/jira/sync").status_code == 200
        outsider = search(c, "bob@acme.test", "staff")
        assert SECRET not in outsider and OPEN in outsider
        member = search(c, "alice@acme.test", "staff,payments")
        assert SECRET in member and OPEN in member
        stranger = search(c, "nobody@elsewhere.test")  # not logged in to Jira: no staff
        assert SECRET not in stranger and OPEN not in stranger
        body = c.post(
            "/v1/query",
            json={"question": "What is the ledger reconciliation?"},
            headers={"X-OpenRAG-User": "bob@acme.test", "X-OpenRAG-Groups": "staff"},
        ).json()
        assert all(SECRET not in prompt for _s, prompt in llm.calls)
        assert all("PAY-" not in (c.get("title") or "") for c in body["citations"])
        member_answer = c.post(
            "/v1/query",
            json={"question": "What is the ledger reconciliation?"},
            headers={"X-OpenRAG-User": "alice@acme.test", "X-OpenRAG-Groups": "payments"},
        ).json()
        assert SECRET in llm.calls[-1][1]
        assert member_answer["citations"][0]["url"].endswith("/browse/PAY-1")


# --- US2: security levels (T027) and restricted comments (T028, T029) -------------


def secured_site(*level_holders: dict[str, Any]) -> tuple[FakeJira, Any]:
    site = FakeJira()
    people(site)
    site.add_project(
        "PAY",
        group("payments"),
        roles={"10001": ("Developers", [user_actor("alice")])},
        # The sync account must be in every level, or Jira hides the level's issues
        # from it and the project fails closed (security review, finding 2).
        levels={"20001": ("Incident", [*level_holders, user("bot")])},
    )
    issue = site.add_issue("PAY", "Breach", SECRET, security="20001", reporter="alice")
    return site, issue


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ([group("security")], ACL(users={"carol@acme.test"})),  # payments AND security
        ([group("payments")], ACL(groups={"payments"})),
        ([user("alice"), user("dave")], ACL(users={"alice@acme.test"})),
        ([role("10001")], ACL(users={"alice@acme.test"})),
        ([holder("reporter")], ACL(users={"alice@acme.test"})),
        ([logged_in()], ACL(groups={"payments"})),
        ([anyone()], ACL(groups={"payments"})),
    ],
)
async def test_security_level_narrows_browse_access(
    level: list[dict[str, Any]], expected: ACL
) -> None:
    site, issue = secured_site(*level)
    (doc,) = visible(await sync(connector(site, logged_in_group="staff"))).values()
    assert doc.acl == expected


async def test_unresolved_level_member_skips_and_withdraws_that_issue() -> None:
    site, issue = secured_site(group("security"), app_role("jira-core"))
    site.add_issue("PAY", "Fine")
    conn = connector(site)
    docs = await sync(conn)
    assert docs[f"jira:{issue.id}"].metadata == {"withdrawn": True}
    assert [d.title for d in visible(docs).values()] == ["PAY-2: Fine"]
    assert [(s.path, s.reason) for s in conn.skipped()] == [("PAY-1", "permission_unresolved")]


async def test_unknown_security_level_fails_closed() -> None:
    site, issue = secured_site(group("security"))
    issue.security = "29999"
    conn = connector(site)
    assert visible(await sync(conn)) == {}
    assert [s.path for s in conn.skipped()] == ["PAY-1"]


async def test_a_level_that_leaves_no_one_withdraws_without_reporting() -> None:
    site, issue = secured_site(user("dave"))  # dave cannot browse PAY
    conn = connector(site)
    docs = await sync(conn)
    assert docs[f"jira:{issue.id}"].metadata == {"withdrawn": True}
    assert conn.skipped() == []


async def test_issue_whose_access_becomes_empty_is_removed() -> None:
    site, issue = secured_site(group("security"))
    first = visible(await sync(connector(site)))
    assert first[f"jira:{issue.id}"].acl.users == {"carol@acme.test"}
    site.groups["security"].members.discard("carol")
    again = await sync(connector(site))
    assert again[f"jira:{issue.id}"].metadata == {"withdrawn": True}


def comment_site(visibility: dict[str, str] | None) -> tuple[FakeJira, Any, Any]:
    site = FakeJira()
    people(site)
    site.add_project(
        "PAY",
        group("payments"),
        roles={"10001": ("Developers", [user_actor("alice"), group_actor("security")])},
    )
    issue = site.add_issue("PAY", "Ledger", "public part")
    site.add_comment(issue, "bob", "everyone on the issue")
    comment = site.add_comment(issue, "alice", SECRET, visibility=visibility)
    return site, issue, comment


async def test_restricted_comment_gets_its_own_narrower_document() -> None:
    site, issue, comment = comment_site(
        {"type": "role", "value": "Developers", "identifier": "10001"}
    )
    docs = visible(await sync(connector(site)))
    issue_doc = docs[f"jira:{issue.id}"]
    assert SECRET not in issue_doc.content and "everyone on the issue" in issue_doc.content
    cdoc = docs[f"jira:{issue.id}#comment-{comment.id}"]
    assert SECRET in cdoc.content
    # Developers = alice + group security; AND browse (payments) = alice, carol
    assert cdoc.acl == ACL(users={"alice@acme.test", "carol@acme.test"})
    assert cdoc.url.endswith(f"/browse/PAY-1?focusedCommentId={comment.id}")
    assert cdoc.metadata == {
        "issue_key": "PAY-1",
        "issue_id": issue.id,
        "project": "PAY",
        "visibility": {"type": "role", "value": "Developers"},
    }


async def test_role_visibility_by_name_when_no_identifier() -> None:
    site, issue, comment = comment_site({"type": "role", "value": "Developers"})
    docs = visible(await sync(connector(site)))
    assert f"jira:{issue.id}#comment-{comment.id}" in docs


async def test_group_visibility_comment() -> None:
    site, issue, comment = comment_site({"type": "group", "value": "security"})
    docs = visible(await sync(connector(site)))
    assert docs[f"jira:{issue.id}#comment-{comment.id}"].acl == ACL(users={"carol@acme.test"})


async def test_comment_as_visible_as_its_issue_stays_in_the_issue() -> None:
    site, issue, comment = comment_site({"type": "group", "value": "payments"})
    docs = visible(await sync(connector(site)))
    assert SECRET in docs[f"jira:{issue.id}"].content
    assert f"jira:{issue.id}#comment-{comment.id}" not in docs


async def test_unresolvable_comment_visibility_skips_only_the_comment() -> None:
    site, issue, comment = comment_site({"type": "role", "value": "Ghosts", "identifier": "777"})
    conn = connector(site)
    docs = await sync(conn)
    assert docs[f"jira:{issue.id}#comment-{comment.id}"].metadata == {"withdrawn": True}
    assert SECRET not in docs[f"jira:{issue.id}"].content
    assert [s.path for s in conn.skipped()] == [f"PAY-1 comment {comment.id}"]


async def test_comment_nobody_may_see_is_withdrawn() -> None:
    site, issue, comment = comment_site({"type": "group", "value": "nobody-group"})
    docs = await sync(connector(site))
    assert docs[f"jira:{issue.id}#comment-{comment.id}"].metadata == {"withdrawn": True}


def test_levels_and_comments_stay_hidden_through_the_api(monkeypatch: pytest.MonkeyPatch) -> None:
    site, issue = secured_site(group("security"))
    site.add_comment(
        issue,
        "alice",
        "wombat developers only",
        visibility={"type": "role", "value": "Developers", "identifier": "10001"},
    )
    site.add_project("LUNCH", logged_in())
    site.add_issue("LUNCH", "Menu", OPEN)
    llm = FakeLLM("See [1].")
    with app_with(site, monkeypatch, llm) as c:
        assert c.post("/v1/sources/jira/sync").status_code == 200
        alice = search(c, "alice@acme.test", "staff,payments")
        assert SECRET not in alice  # in payments but not in the level
        carol = search(c, "carol@acme.test", "staff,payments,security")
        assert SECRET in carol
        hits = c.post(
            "/v1/search",
            json={"query": "wombat developers", "top_k": 20},
            headers={"X-OpenRAG-User": "carol@acme.test", "X-OpenRAG-Groups": "payments,security"},
        ).json()
        assert not any("wombat" in h["chunk"]["content"] for h in hits)  # not a Developer
        c.post(
            "/v1/query",
            json={"question": "ledger reconciliation breach"},
            headers={"X-OpenRAG-User": "alice@acme.test", "X-OpenRAG-Groups": "payments"},
        )
        assert all(SECRET not in prompt for _s, prompt in llm.calls)
