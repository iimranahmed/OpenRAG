"""Spec 016 security review: an earlier indexed copy never keeps wider access than Jira
gives now. Each test syncs into a real (in-memory) store through ``ingest`` twice and
checks who can still find the text, so a withdrawal that never reaches the store fails.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fake_jira import TOKEN, FakeJira, anyone, app_role, group, holder, role, user, user_actor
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
        """Whether a member of the site-wide group ``everyone`` with this email finds it."""
        caller = Principal(user_id=email, groups={"everyone"})
        hits = await self.store.search(text, caller, 50)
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


# --- finding 3: comment documents that are not yielded again are withdrawn ----------


async def test_lifted_comment_restriction_withdraws_the_separate_copy() -> None:
    """Lifting a restriction while the issue narrows: the old comment copy (Devs) would
    be wider than the issue (alice only) now is."""
    site = FakeJira()
    team(site)
    site.add_project(
        "PAY",
        group("everyone"),
        roles={"10": ("Devs", [user_actor("alice"), user_actor("bob"), user_actor("bot")])},
        levels={"L1": ("Alice only", [user("alice"), user("bot")])},
    )
    issue = site.add_issue("PAY", "Acquisition", "plain")
    comment = site.add_comment(
        issue, "alice", SECRET, visibility={"type": "role", "value": "Devs", "identifier": "10"}
    )
    index = Index()
    await index.sync(connector(site))

    comment.visibility = None
    issue.security = "L1"
    later(issue)
    await index.sync(connector(site))
    assert await index.finds("alice@acme.test")
    assert not await index.finds("bob@acme.test")


def comment_site(bot_in_devs: bool = True) -> tuple[FakeJira, object, object]:
    site = FakeJira()
    team(site)
    site.add_group("secteam", "alice")
    actors = [user_actor("alice"), user_actor("bob")] + ([user_actor("bot")] if bot_in_devs else [])
    site.add_project("PAY", group("everyone"), roles={"10": ("Devs", actors)})
    issue = site.add_issue("PAY", "Acquisition", "plain")
    comment = site.add_comment(
        issue, "alice", SECRET, visibility={"type": "role", "value": "Devs", "identifier": "10"}
    )
    return site, issue, comment


async def test_comment_re_restricted_out_of_sight_is_withdrawn() -> None:
    """probe1 p2: the comment is re-restricted to a group the connector account is not
    in, so Jira stops listing it to the connector. Its old document (Devs) must go."""
    site, issue, comment = comment_site()
    index = Index()
    await index.sync(connector(site))
    assert await index.finds("bob@acme.test")

    issue.comments.remove(comment)  # what Jira does when the bot may no longer see it
    later(issue)
    await index.sync(connector(site))
    assert not await index.finds("bob@acme.test")
    assert not await index.finds("alice@acme.test")
    assert await index.finds("bob@acme.test", "plain")


async def test_deleted_comment_is_withdrawn_and_others_stay() -> None:
    site, issue, comment = comment_site()
    other = site.add_comment(
        issue,
        "alice",
        "second restricted note",
        visibility={"type": "role", "value": "Devs", "identifier": "10"},
    )
    index = Index()
    await index.sync(connector(site))
    issue.comments.remove(comment)
    later(issue)
    await index.sync(connector(site))
    assert not await index.finds("bob@acme.test")
    assert await index.finds("bob@acme.test", "second restricted note")
    assert other in issue.comments


async def test_withdrawing_an_issue_withdraws_comments_it_no_longer_lists() -> None:
    site, issue, comment = comment_site()
    site.add_group("nobody")
    site.projects["PAY"].levels = {"L9": ("Nobody", [group("nobody")])}
    index = Index()
    await index.sync(connector(site))
    issue.comments.remove(comment)
    issue.security = "L9"  # no one may see the issue now
    later(issue)
    await index.sync(connector(site))
    assert not await index.finds("bob@acme.test")
    assert not await index.finds("bob@acme.test", "plain")


# --- finding 4: a project the account can no longer browse ---------------------------


async def test_project_the_account_cannot_browse_any_more_is_withdrawn() -> None:
    """probe1 p3: HR was public; the account loses browse on HR. Its public copies must
    go, and PAY's narrowing in the same sync must still apply."""
    site = FakeJira()
    team(site)
    site.add_group("payments", "alice", "bot")
    pay = site.add_project("PAY", anyone())
    site.add_project("HR", anyone())
    site.add_issue("HR", "Salary bands", SECRET)
    site.add_issue("PAY", "Ledger", "ledger reconciliation")
    index = Index()
    await index.sync(connector(site, projects=["PAY", "HR"]))
    assert await index.finds("bob@acme.test")

    site.browse = {"PAY"}
    pay.grants = [group("payments")]
    result = await index.sync(connector(site, projects=["PAY", "HR"]))
    assert [(s.path, s.reason) for s in result.skipped] == [("HR", "unreadable")]
    assert not await index.finds("bob@acme.test")
    assert not await index.finds("alice@acme.test")
    assert not await index.finds("bob@acme.test", "ledger reconciliation")


async def test_unresolvable_project_withdraws_issues_jira_no_longer_lists() -> None:
    """A project skipped as unresolved is withdrawn from the stores, including issues
    the connector can no longer find by searching Jira."""
    site = FakeJira()
    team(site)
    project = site.add_project("PAY", anyone())
    issue = site.add_issue("PAY", "Was public", SECRET)
    index = Index()
    await index.sync(connector(site))
    site.issues.remove(issue)  # no longer listed to the connector
    project.grants = [app_role("jira-core")]
    await index.sync(connector(site))
    assert not await index.finds("bob@acme.test")


# --- finding 2: a security level that excludes the sync account -----------------------


def level_site(*level: dict[str, object]) -> tuple[FakeJira, object]:
    site = FakeJira()
    team(site)
    site.add_group("secteam", "alice")
    site.add_project("PAY", group("everyone"), levels={"L1": ("Security team", list(level))})
    issue = site.add_issue("PAY", "Gateway", SECRET)
    return site, issue


@pytest.mark.parametrize("full", [False, True])
async def test_issue_moved_to_a_level_hiding_it_from_the_account_is_withdrawn(
    full: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """probe1 p1: the issue goes under a level the sync account is not in, so Jira's
    search stops returning it to the connector, incremental or full. The project fails
    closed, naming the level, and the old copy goes."""
    site, issue = level_site(group("secteam"))
    levels, site.projects["PAY"].levels = site.projects["PAY"].levels, {}
    index = Index()
    await index.sync(connector(site))
    assert await index.finds("bob@acme.test")

    site.projects["PAY"].levels = levels  # the level is added, and the issue moved into it
    issue.security = "L1"  # type: ignore[attr-defined]
    site.hidden.add(issue.id)  # type: ignore[attr-defined]
    later(issue)
    result = await index.sync(connector(site), full=full)
    assert [(s.path, s.reason) for s in result.skipped] == [("PAY", "permission_unresolved")]
    assert "security level Security team does not include the sync account" in caplog.text
    assert not await index.finds("bob@acme.test")
    assert not await index.finds("alice@acme.test")


@pytest.mark.parametrize(
    "holder",
    [
        user("bot"),
        group("everyone"),
        role("10"),
        holder("projectLead"),
        anyone(),
        holder("applicationRole"),
    ],
    ids=["user", "group", "role", "lead", "anyone", "logged-in"],
)
async def test_a_level_that_includes_the_account_is_mirrored(holder: dict[str, object]) -> None:
    site, issue = level_site(holder, user("alice"))
    site.projects["PAY"].roles = {"10": ("Sync", [user_actor("bot")])}
    site.projects["PAY"].lead = "bot"
    issue.security = "L1"  # type: ignore[attr-defined]
    conn = connector(site, logged_in_group="staff")
    index = Index()
    result = await index.sync(conn)
    assert result.skipped == []
    assert await index.finds("alice@acme.test")


@pytest.mark.parametrize(
    "holder",
    [holder("reporter"), holder("assignee"), holder("userCustomField", "customfield_1")],
)
async def test_per_issue_level_holders_do_not_count_as_the_account(
    holder: dict[str, object],
) -> None:
    """Whether the account is the reporter differs per issue, so it can't vouch for the
    level: issues it is not on are hidden from it."""
    site, _ = level_site(holder)
    result = await Index().sync(connector(site))
    assert [(s.path, s.reason) for s in result.skipped] == [("PAY", "permission_unresolved")]


async def test_adding_the_account_to_the_level_brings_the_project_back() -> None:
    """Only the account's own groups changed: the fingerprint must still force a full
    re-index, or issues not updated since would stay withdrawn."""
    site, issue = level_site(group("secteam"))
    issue.security = "L1"  # type: ignore[attr-defined]
    site.add_project("CORE", group("everyone"))
    site.add_issue("CORE", "Other", "keeps the cursor moving")
    issue.updated -= timedelta(days=1)  # type: ignore[attr-defined]  # before the cursor
    index = Index()
    result = await index.sync(connector(site, projects=["PAY", "CORE"]))
    assert [s.path for s in result.skipped] == ["PAY"]
    site.groups["secteam"].members.add("bot")
    result = await index.sync(connector(site, projects=["PAY", "CORE"]))
    assert result.skipped == []
    assert await index.finds("alice@acme.test")  # not updated, yet indexed again
    assert not await index.finds("bob@acme.test")


# --- finding 5: deactivated Jira accounts --------------------------------------------


@pytest.mark.parametrize("grant", ["role actor", "user grant", "project lead", "reporter"])
async def test_a_deactivated_account_gets_no_access(grant: str) -> None:
    """probe1 p4: a deactivated account keeps no access through any individual grant."""
    site = FakeJira()
    team(site)
    site.users["alice"].active = False
    holders = {
        "role actor": role("10"),
        "user grant": user("alice"),
        "project lead": holder("projectLead"),
        "reporter": holder("reporter"),
    }
    site.add_project(
        "PAY",
        holders[grant],
        user("bob"),
        roles={"10": ("Devs", [user_actor("alice")])},
        lead="alice",
    )
    site.add_issue("PAY", "Payroll", SECRET, reporter="alice")
    index = Index()
    await index.sync(connector(site))
    assert await index.finds("bob@acme.test")
    assert not await index.finds("alice@acme.test")


async def test_deactivating_an_account_forces_a_full_reindex() -> None:
    """Deactivation does not update the issues, so the fingerprint must see it."""
    site = FakeJira()
    team(site)
    site.add_project("PAY", user("alice"), user("bob"))
    site.add_issue("PAY", "Payroll", SECRET)
    site.add_issue("PAY", "Later", "moves the cursor")
    index = Index()
    await index.sync(connector(site))
    site.users["alice"].active = False
    site.requests.clear()
    await index.sync(connector(site))
    assert "updated >=" not in site.calls("/rest/api/3/search/jql")[0].url.params["jql"]
    assert not await index.finds("alice@acme.test")
    assert await index.finds("bob@acme.test")


# --- finding 6: a missing or malformed security field ---------------------------------


@pytest.mark.parametrize(
    "field",
    [None, "L1", {"name": "no id"}, ["L1"]],
    ids=["absent", "a string", "no id", "a list"],
)
async def test_unreadable_security_field_fails_closed(field: object) -> None:
    """With a security scheme, an issue whose security field is missing or not
    understood is skipped and withdrawn, not indexed with the project's access."""
    site, issue = level_site(group("secteam"), user("bot"))
    index = Index()
    await index.sync(connector(site))
    assert await index.finds("bob@acme.test")
    if field is None:
        issue.omit.add("security")  # type: ignore[attr-defined]
    else:
        issue.extra["security"] = field  # type: ignore[attr-defined]
    later(issue)
    result = await index.sync(connector(site))
    assert [(s.path, s.reason) for s in result.skipped] == [("PAY-1", "permission_unresolved")]
    assert not await index.finds("bob@acme.test")


async def test_malformed_security_field_fails_closed_without_a_scheme() -> None:
    site = FakeJira()
    team(site)
    site.add_project("PAY", group("everyone"))
    site.add_issue("PAY", "Gateway", SECRET).extra["security"] = "L1"
    result = await Index().sync(connector(site))
    assert [(s.path, s.reason) for s in result.skipped] == [("PAY-1", "permission_unresolved")]


async def test_no_security_field_is_fine_without_a_scheme() -> None:
    site = FakeJira()
    team(site)
    site.add_project("PAY", group("everyone"))
    site.add_issue("PAY", "Gateway", SECRET).omit.add("security")
    index = Index()
    result = await index.sync(connector(site))
    assert result.skipped == []
    assert await index.finds("bob@acme.test")
