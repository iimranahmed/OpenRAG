"""Spec 016 (T007): account ids to emails, group members; cached per sync."""

from __future__ import annotations

import httpx
from fake_jira import EMAIL, TOKEN, URL, FakeJira

from openrag.connectors.atlassian.client import AtlassianClient
from openrag.connectors.atlassian.identity import IdentityResolver


def _client(site: FakeJira) -> AtlassianClient:
    return AtlassianClient(URL, EMAIL, TOKEN, transport=site.transport())


async def test_emails_in_batches_of_200_cached_and_lower_cased() -> None:
    site = FakeJira()
    for i in range(250):
        site.add_user(f"a{i}", f"User{i}@Acme.Test")
    site.add_user("hidden", None)
    async with _client(site) as c:
        ids = IdentityResolver(c)
        await ids.resolve_emails([f"a{i}" for i in range(250)] + ["hidden", "a1"])
        await ids.resolve_emails(["a1", "a2"])  # cached: no new call
        assert ids.email("a7") == "user7@acme.test"
        assert ids.email("hidden") is None
        assert ids.hidden_count == 1
    calls = site.calls("/rest/api/3/user/bulk")
    assert len(calls) == 2
    assert max(len(c.url.params.get_list("accountId")) for c in calls) == 200


async def test_unknown_account_counts_as_hidden() -> None:
    site = FakeJira()
    async with _client(site) as c:
        ids = IdentityResolver(c)
        await ids.resolve_emails(["gone"])
        assert ids.email("gone") is None
        assert ids.hidden_count == 1


async def test_deactivated_accounts_have_no_email_and_are_not_counted_hidden() -> None:
    """Security review 5: Jira gives a deactivated account nothing; neither do we."""
    site = FakeJira()
    site.add_user("gone", "gone@acme.test").active = False
    site.add_user("left", "left@acme.test")
    async with _client(site) as c:
        ids = IdentityResolver(c)
        await ids.resolve_emails(["gone"])
        ids.remember({"accountId": "left", "emailAddress": "left@acme.test", "active": False})
        assert ids.email("gone") is None
        assert ids.email("left") is None
        assert ids.hidden_count == 0


async def test_group_members_paged_active_only_and_cached() -> None:
    site = FakeJira()
    site.add_user("a", "a@acme.test")
    site.add_user("b", "B@acme.test")
    site.add_user("c", None)
    site.add_user("d", "d@acme.test").active = False
    site.add_user("e", "e@acme.test")
    site.add_group("payments", "a", "b", "c", "d", "e")
    async with _client(site) as c:
        ids = IdentityResolver(c)
        members = await ids.group_members("payments", "gid-payments")
        again = await ids.group_members("payments")
        assert members == again == frozenset({"a@acme.test", "b@acme.test", "e@acme.test"})
        assert ids.expanded == {"payments": "gid-payments"}
    calls = site.calls("/rest/api/3/group/member")
    assert len(calls) == 2  # two pages of two (inactive user left out), fetched once
    assert all(c.url.params["includeInactiveUsers"] == "false" for c in calls)


async def test_group_members_by_name_when_the_id_is_unknown() -> None:
    site = FakeJira()
    site.add_user("a", "a@acme.test")
    site.add_group("ops", "a")
    async with _client(site) as c:
        ids = IdentityResolver(c)
        assert await ids.group_members("ops") == frozenset({"a@acme.test"})
    assert site.calls("/rest/api/3/group/member")[0].url.params["groupname"] == "ops"


async def test_missing_group_has_no_members() -> None:
    site = FakeJira()
    async with _client(site) as c:
        assert await IdentityResolver(c).group_members("nope") == frozenset()


def test_fake_site_rejects_a_wrong_token() -> None:
    site = FakeJira()
    request = httpx.Request("GET", f"{URL}/rest/api/3/myself", headers={"authorization": "x"})
    assert site.handle(request).status_code == 401
