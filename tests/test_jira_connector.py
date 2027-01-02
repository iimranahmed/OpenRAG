"""Spec 016: the Jira connector: documents, fetching, cursor, errors, secrets."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fake_jira import T0, TOKEN, URL, FakeJira, group, user, user_actor
from jira_helpers import connector, sync, visible

from openrag.connectors.errors import SourceUnavailable
from openrag.connectors.jira import Cursor
from openrag.core.models import DocumentSelector, SourceType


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


# --- US3: cursor and incremental syncs (T034-T036) --------------------------------


def test_cursor_round_trip_and_format() -> None:
    cur = Cursor(
        datetime(2026, 12, 31, 9, 14, 2, tzinfo=UTC), "ab" * 32, {"payments": "gid-1", "ops": None}
    )
    text = str(cur)
    when, perm, exp = text.split("|")
    assert when == "2026-12-31T09:14:02Z" and perm == "perm=" + "ab" * 32 and exp.startswith("exp=")
    assert "=" not in exp[4:]
    assert Cursor.parse(text) == cur
    empty = Cursor(None, "cd" * 32)
    assert str(empty).startswith("|perm=") and Cursor.parse(str(empty)) == empty


@pytest.mark.parametrize(
    "text",
    [None, "", "garbage", "1798469760.46|access=f1b5", "x|perm=a|exp=!!!", "2026|perm=a|exp="],
)
def test_unreadable_cursors_mean_a_full_sync(text: str | None) -> None:
    assert Cursor.parse(text) is None


def _site_with_issues(n: int = 4) -> FakeJira:
    site = payments_site()
    for i in range(n):
        site.add_issue("PAY", f"issue {i}", updated=T0 + timedelta(hours=i))
    return site


async def test_cursor_is_none_until_fetch_completes() -> None:
    site = _site_with_issues()
    conn = connector(site)
    stream = conn.fetch()
    await anext(stream)
    assert conn.cursor() is None
    async for _ in stream:
        pass
    assert Cursor.parse(conn.cursor()).updated == T0 + timedelta(hours=3)  # type: ignore[union-attr]


async def test_second_sync_fetches_only_changed_issues() -> None:
    site = _site_with_issues()
    first = connector(site)
    await sync(first)
    edited, commented = site.issues[1], site.issues[2]
    later = T0 + timedelta(days=2)
    edited.summary, edited.updated = "edited", later
    site.add_comment(commented, "bob", "new comment", created=later)
    commented.updated = later + timedelta(seconds=30)
    site.requests.clear()
    second = connector(site)
    docs = await sync(second, since=first.cursor())
    # the two changed issues, plus PAY-4 at the old cursor (5-minute overlap); not PAY-1
    assert sorted(d.metadata["key"] for d in docs.values()) == ["PAY-2", "PAY-3", "PAY-4"]
    assert "new comment" in docs[f"jira:{commented.id}"].content
    (search,) = site.calls("/rest/api/3/search/jql")[:1]
    assert 'updated >= "2026/12/01 11:55"' in search.url.params["jql"]  # 12:00 - 5 min
    assert Cursor.parse(second.cursor()).updated == later + timedelta(seconds=30)  # type: ignore[union-attr]


async def test_jql_dates_use_the_accounts_time_zone() -> None:
    site = _site_with_issues(1)
    site.time_zone = "Asia/Kolkata"
    first = connector(site)
    await sync(first)
    site.requests.clear()
    await sync(connector(site), since=first.cursor())
    jql = site.calls("/rest/api/3/search/jql")[0].url.params["jql"]
    assert 'updated >= "2026/12/01 14:25"' in jql  # 09:00 UTC - 5 min, at UTC+05:30


async def test_nothing_changed_keeps_the_cursor_position() -> None:
    site = _site_with_issues()
    first = connector(site)
    await sync(first)
    second = connector(site)
    docs = await sync(second, since=first.cursor())
    assert len(docs) <= 1  # only the overlap window
    assert Cursor.parse(second.cursor()).updated == Cursor.parse(first.cursor()).updated  # type: ignore[union-attr]


async def test_full_sync_ignores_the_cursor() -> None:
    site = _site_with_issues()
    first = connector(site)
    await sync(first)
    assert len(await sync(connector(site), since=None)) == 4


def _permission_site() -> FakeJira:
    site = FakeJira()
    for name in ("alice", "bob", "carol", "dave"):
        site.add_user(name, f"{name}@acme.test")
    site.add_group("payments", "alice", "carol")
    site.add_group("security", "carol")
    site.add_project(
        "PAY",
        group("payments"),
        roles={"10001": ("Developers", [user_actor("alice")])},
        levels={"20001": ("Incident", [group("security"), user("bot")])},
    )
    site.add_issue("PAY", "old", updated=T0)
    site.add_issue("PAY", "secret", updated=T0, security="20001")
    issue = site.add_issue("PAY", "commented", updated=T0)
    site.add_comment(issue, "alice", "ops only", visibility={"type": "group", "value": "ops"})
    site.add_group("ops", "alice", "bob")
    return site


@pytest.mark.parametrize(
    "change",
    [
        "grant removed",
        "user removed from role",
        "level member changed",
        "expanded group membership changed",
        "comment-only group membership changed",
        "logged_in_group changed",
        "project list changed",
    ],
)
async def test_permission_changes_trigger_a_full_reindex(change: str) -> None:
    site = _permission_site()
    site.add_project("CORE", group("payments"))
    opts: dict[str, object] = {"logged_in_group": "staff"}
    first = connector(site, **opts)
    await sync(first)
    if change == "grant removed":
        site.projects["PAY"].grants = [user("alice")]
    elif change == "user removed from role":
        site.projects["PAY"].roles["10001"] = ("Developers", [])
    elif change == "level member changed":
        site.projects["PAY"].levels["20001"] = ("Incident", [group("payments"), user("bot")])
    elif change == "expanded group membership changed":
        site.groups["security"].members.add("alice")
    elif change == "comment-only group membership changed":
        site.groups["ops"].members.discard("alice")
    elif change == "logged_in_group changed":
        opts["logged_in_group"] = "employees"
    else:
        opts["projects"] = ["PAY", "CORE"]
    site.requests.clear()
    docs = await sync(connector(site, **opts), since=first.cursor())
    assert "updated >=" not in site.calls("/rest/api/3/search/jql")[0].url.params["jql"]
    assert {d.metadata.get("key") for d in visible(docs).values()} >= {"PAY-1", "PAY-3"}


async def test_unchanged_permissions_stay_incremental() -> None:
    site = _permission_site()
    first = connector(site)
    await sync(first)
    site.requests.clear()
    await sync(connector(site), since=first.cursor())
    assert "updated >=" in site.calls("/rest/api/3/search/jql")[0].url.params["jql"]


async def test_comment_group_membership_change_reaches_the_comment() -> None:
    """A group expanded only for a restricted comment is re-checked (E in the cursor)."""
    site = _permission_site()
    issue = site.issues[2]
    first = connector(site)
    docs = visible(await sync(first))
    cid = f"jira:{issue.id}#comment-{issue.comments[0].id}"
    assert docs[cid].acl.users == {"alice@acme.test"}  # payments AND ops
    assert "ops" in Cursor.parse(first.cursor()).expanded  # type: ignore[union-attr]
    site.groups["ops"].members.discard("alice")
    again = await sync(connector(site), since=first.cursor())
    assert again[cid].metadata == {"withdrawn": True}


async def test_expanded_groups_accumulate_then_reset_on_full_sync() -> None:
    site = _permission_site()
    first = connector(site)
    await sync(first)
    groups_first = set(Cursor.parse(first.cursor()).expanded)  # type: ignore[union-attr]
    assert {"ops", "payments", "security"} <= groups_first
    second = connector(site)
    await sync(second, since=first.cursor())  # nothing changed: keeps old entries
    assert set(Cursor.parse(second.cursor()).expanded) == groups_first  # type: ignore[union-attr]
    site.issues[2].comments.clear()
    site.issues[1].security = None
    third = connector(site)
    await sync(third)  # full: only what it expanded now
    assert set(Cursor.parse(third.cursor()).expanded) == set()  # type: ignore[union-attr]


async def test_failed_sync_keeps_the_stored_cursor_and_redoes_the_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient
    from jira_helpers import jira_source, no_sleep

    from openrag.api.app import create_app
    from openrag.connectors.jira import JiraConnector
    from openrag.core.config import OpenRAGConfig

    site = _site_with_issues(5)
    monkeypatch.setattr(JiraConnector, "transport", site.transport())
    monkeypatch.setattr(JiraConnector, "sleep", staticmethod(no_sleep))
    with TestClient(create_app(OpenRAGConfig(sources=[jira_source()]))) as c:
        assert c.post("/v1/sources/jira/sync").status_code == 200
        cursor = c.get("/v1/sources").json()[0]["cursor"]
        for issue in site.issues:
            issue.updated += timedelta(days=3)
        site.fail(
            "/rest/api/3/search/jql",
            *[httpx.Response(200, json={"issues": [], "nextPageToken": "2"})],
        )
        site.fail("/rest/api/3/search/jql", *[httpx.Response(503) for _ in range(5)])
        r = c.post("/v1/sources/jira/sync")
        assert r.status_code == 409
        assert "stopped responding after 5 attempts" in r.json()["detail"]
        assert c.get("/v1/sources").json()[0]["cursor"] == cursor
        assert c.post("/v1/sources/jira/sync").json()["documents"] == 5  # the range again
        r = c.post(
            "/v1/search",
            json={"query": "issue 3"},
            headers={"X-OpenRAG-User": "alice@acme.test", "X-OpenRAG-Groups": "payments"},
        )
        chunk_ids = [h["chunk"]["id"] for h in r.json()]
        assert chunk_ids and len(chunk_ids) == len(set(chunk_ids))  # one copy after re-indexing


# --- US4: whole-source errors and secret hygiene (T039-T042) ----------------------


async def _fails(site: FakeJira, **options: object) -> SourceUnavailable:
    conn = connector(site, **options)
    written = []
    with pytest.raises(SourceUnavailable) as exc:
        async for doc in conn.fetch():
            written.append(doc)
    assert written == []  # detected before anything is written
    assert conn.cursor() is None
    assert exc.value.source == "jira" and exc.value.path == URL
    return exc.value


async def test_missing_token_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JIRA_TOKEN")
    err = await _fails(payments_site())
    assert err.reason == "environment variable JIRA_TOKEN is not set (the Jira API token)"


async def test_wrong_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIRA_TOKEN", "wrong")
    err = await _fails(payments_site())
    assert err.reason == (
        "rejected the credentials for bot@acme.test: check auth.email and the API token"
    )


async def test_unreachable_site() -> None:
    site = payments_site()
    site.fail("/rest/api/3/myself", *[httpx.Response(502) for _ in range(5)])
    assert (await _fails(site)).reason == "is not reachable: HTTP 502"


async def test_network_failure() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    site = payments_site()
    site.transport = lambda: httpx.MockTransport(refuse)  # type: ignore[method-assign]
    assert (await _fails(site)).reason == "is not reachable: ConnectError"


async def test_account_without_administer_jira() -> None:
    site = payments_site()
    site.admin = False
    err = await _fails(site)
    assert 'needs the "Administer Jira" global permission' in err.reason


@pytest.mark.parametrize("browse", [{"PAY"}, None])
async def test_unknown_or_unbrowsable_project_is_skipped_and_withdrawn(
    browse: set[str] | None, caplog: pytest.LogCaptureFixture
) -> None:
    """Review 4: one unreadable project does not stop the others; its earlier documents
    are withdrawn from the stores (Jira can no longer list them to the connector)."""
    site = payments_site()
    site.add_project("HR", group("payments"))
    site.add_issue("PAY", "still synced")
    site.browse = browse
    key = "HR" if browse is not None else "NOPE"
    conn = connector(site, projects=["PAY", key])
    docs = await sync(conn)
    assert [d.metadata["key"] for d in visible(docs).values()] == ["PAY-1"]
    assert [(s.path, s.reason) for s in conn.skipped()] == [(key, "unreadable")]
    assert docs[f"jira:project/{key}"].replaces == DocumentSelector(
        source_name="jira", id_prefix="jira:", metadata={"project": key}
    )
    assert conn.cursor() is not None
    assert f"skipped {key} (unreadable: the project does not exist" in caplog.text


async def test_team_managed_project() -> None:
    site = payments_site()
    site.projects["PAY"].style = "next-gen"
    err = await _fails(site)
    assert (
        err.reason == "project PAY is team-managed; only company-managed projects are supported yet"
    )


def test_errors_become_409_with_the_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient
    from jira_helpers import jira_source, no_sleep

    from openrag.api.app import create_app
    from openrag.connectors.jira import JiraConnector
    from openrag.core.config import OpenRAGConfig

    site = payments_site()
    site.projects["PAY"].style = "next-gen"
    monkeypatch.setattr(JiraConnector, "transport", site.transport())
    monkeypatch.setattr(JiraConnector, "sleep", staticmethod(no_sleep))
    with TestClient(create_app(OpenRAGConfig(sources=[jira_source()]))) as c:
        r = c.post("/v1/sources/jira/sync")
        assert r.status_code == 409
        assert r.json()["detail"] == (
            f"Source 'jira': {URL} project PAY is team-managed; "
            "only company-managed projects are supported yet"
        )
        assert c.get("/v1/sources").json()[0]["cursor"] is None


async def test_the_token_never_leaks(caplog: pytest.LogCaptureFixture) -> None:
    import base64

    caplog.set_level(logging.DEBUG)
    site = payments_site()
    site.add_user("ghost", None)
    site.projects["OPS"] = site.add_project("OPS", group("payments"), holder_unresolvable())
    issue = site.add_issue("PAY", "Leak check", reporter="ghost")
    site.add_comment(issue, "alice", "hello")
    texts: list[str] = []
    conn = connector(site, projects=["PAY", "OPS"])
    docs = await sync(conn)
    texts += [d.model_dump_json() for d in docs.values()]
    texts += [s.model_dump_json() for s in conn.skipped()]
    texts.append(str(conn.cursor()))
    site.fail("/rest/api/3/search/jql", *[httpx.Response(500) for _ in range(5)])
    with pytest.raises(SourceUnavailable) as exc:
        await sync(connector(site))
    texts += [str(exc.value), repr(exc.value), caplog.text]
    encoded = base64.b64encode(f"bot@acme.test:{TOKEN}".encode()).decode()
    assert not any(TOKEN in t or encoded in t for t in texts)


def holder_unresolvable() -> dict[str, str]:
    return {"type": "applicationRole", "parameter": "jira-servicedesk"}
