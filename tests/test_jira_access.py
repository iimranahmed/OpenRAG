"""Spec 016: access terms, holder resolution and ACL conversion (T008), and the
"both must hold" intersection rule (T026). Security-critical: nothing here may let
anyone see what Jira would not show them (constitution Principle I)."""

from __future__ import annotations

import itertools
import random
from typing import Any

import pytest
from fake_jira import anyone, app_role, group, holder, logged_in, role, user

from openrag.connectors.jira.access import (
    ANYONE,
    LOGGED_IN,
    HolderContext,
    Unresolved,
    group_term,
    intersect,
    resolve_all,
    resolve_holder,
    to_acl,
    user_term,
)
from openrag.core.models import Principal

EMAILS = {
    "alice": "alice@acme.test",
    "bob": "Bob@Acme.Test",
    "ghost": None,
    "lead": "lead@acme.test",
}


def ctx(logged_in_group: str | None = "staff", **kw: Any) -> HolderContext:
    return HolderContext(
        logged_in_group=logged_in_group,
        email=lambda account: EMAILS[account],
        roles=kw.pop(
            "roles", {"10002": frozenset({user_term("alice@acme.test"), group_term("devs")})}
        ),
        lead=kw.pop("lead", "lead"),
    )


ISSUE = {
    "reporter": {"accountId": "bob"},
    "assignee": None,
    "customfield_1": [{"accountId": "alice"}, {"accountId": "ghost"}],
    "customfield_2": {"name": "auditors", "groupId": "gid-auditors"},
}


@pytest.mark.parametrize(
    ("h", "expected"),
    [
        (anyone(), {ANYONE}),
        (logged_in(), {LOGGED_IN}),
        (group("payments"), {group_term("payments")}),
        ({"type": "group", "group": {"name": "ops"}, "value": "gid-ops"}, {group_term("ops")}),
        (user("bob"), {user_term("bob@acme.test")}),
        (user("ghost"), set()),  # hidden email: dropped, never widened
        (role("10002"), {user_term("alice@acme.test"), group_term("devs")}),
        (holder("projectLead"), {user_term("lead@acme.test")}),
        (holder("reporter"), {user_term("bob@acme.test")}),
        (holder("assignee"), set()),  # nobody assigned
        (holder("userCustomField", "customfield_1"), {user_term("alice@acme.test")}),
        (holder("groupCustomField", "customfield_2"), {group_term("auditors")}),
        (holder("userCustomField", "customfield_9"), set()),  # field not on the issue
    ],
)
def test_holders_resolve_to_terms(h: dict[str, Any], expected: set[object]) -> None:
    assert resolve_holder(h, ctx(), ISSUE) == frozenset(expected)


@pytest.mark.parametrize(
    "h",
    [
        app_role("jira-software"),  # one product's users: not resolvable to OpenRAG names
        holder("sd.customer.portal.only"),
        holder("reporterWithCreatePermission"),
        holder("somethingNew", "x"),
        role("404"),  # a role we could not read
    ],
)
def test_unresolvable_holders_fail_closed(h: dict[str, Any]) -> None:
    with pytest.raises(Unresolved):
        resolve_holder(h, ctx(), ISSUE)


def test_logged_in_grant_needs_the_configured_group() -> None:
    with pytest.raises(Unresolved, match="logged_in_group"):
        resolve_holder(logged_in(), ctx(logged_in_group=None), ISSUE)


def test_per_issue_holders_are_empty_without_an_issue() -> None:
    for kind in ("reporter", "assignee"):
        assert resolve_holder(holder(kind), ctx(), None) == frozenset()
    assert resolve_holder(holder("userCustomField", "customfield_1"), ctx(), None) == frozenset()


def test_resolve_all_is_the_union_and_any_unresolved_fails() -> None:
    assert resolve_all([group("a"), user("bob")], ctx(), None) == {
        group_term("a"),
        user_term("bob@acme.test"),
    }
    with pytest.raises(Unresolved):
        resolve_all([group("a"), app_role("jira-core")], ctx(), None)


def test_to_acl() -> None:
    acl = to_acl(frozenset({ANYONE, group_term("g"), user_term("u@x.test")}), None)
    assert acl.public and acl.groups == {"g"} and acl.users == {"u@x.test"}
    assert to_acl(frozenset({LOGGED_IN}), "staff").groups == {"staff"}
    assert not to_acl(frozenset({LOGGED_IN}), "staff").public
    nobody = to_acl(frozenset(), "staff")
    assert not nobody.public and not nobody.users and not nobody.groups
    with pytest.raises(ValueError):
        to_acl(frozenset({LOGGED_IN}), None)


def test_user_terms_are_lower_cased_and_group_names_kept() -> None:
    assert user_term("Bob@Acme.Test") == user_term("bob@acme.test")
    assert group_term("Payments") != group_term("payments")


# --- T026: the intersection rule (browse AND security level; issue AND comment) -----

MEMBERS = {
    "payments": frozenset({"alice@acme.test", "carol@acme.test"}),
    "security": frozenset({"carol@acme.test", "dave@acme.test"}),
}


class Members:
    def __init__(self, groups: dict[str, frozenset[str]]) -> None:
        self.groups = groups
        self.asked: list[str] = []

    async def __call__(self, name: str) -> frozenset[str]:
        self.asked.append(name)
        return self.groups.get(name, frozenset())


A, C, D = (user_term(f"{n}@acme.test") for n in ("alice", "carol", "dave"))
PAY, SEC = group_term("payments"), group_term("security")


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ({ANYONE}, {SEC}, {SEC}),
        ({SEC}, {ANYONE}, {SEC}),
        ({ANYONE}, {ANYONE}, {ANYONE}),
        ({LOGGED_IN}, {SEC, A}, {SEC, A}),
        ({LOGGED_IN, PAY}, {LOGGED_IN}, {LOGGED_IN}),
        ({ANYONE}, {LOGGED_IN}, {LOGGED_IN}),
        ({PAY}, {PAY, D}, {PAY}),
        ({A, D}, {SEC}, {D}),  # users kept only if in the other side's group
        ({PAY}, {SEC}, {C}),  # two groups: their common members, as users
        ({PAY}, {A}, {A}),
        ({PAY}, {D}, set()),
        ({PAY}, set(), set()),
        (set(), {ANYONE}, set()),
    ],
)
async def test_intersection_rules(a: set[object], b: set[object], expected: set[object]) -> None:
    assert await intersect(frozenset(a), frozenset(b), Members(MEMBERS)) == frozenset(expected)


async def test_groups_are_expanded_only_when_needed() -> None:
    members = Members(MEMBERS)
    await intersect(frozenset({PAY}), frozenset({PAY}), members)
    await intersect(frozenset({LOGGED_IN}), frozenset({SEC}), members)
    assert members.asked == []
    await intersect(frozenset({PAY}), frozenset({SEC}), members)
    assert sorted(set(members.asked)) == ["payments", "security"]


def _jira_allows(
    terms: frozenset[object], email: str | None, groups: dict[str, frozenset[str]]
) -> bool:
    """What Jira itself would show: the reference model for the property test."""
    if ANYONE in terms:
        return True
    if email is None:
        return False
    return (
        LOGGED_IN in terms
        or user_term(email) in terms
        or any(t.kind == "group" and email in groups.get(t.value, frozenset()) for t in terms)  # type: ignore[attr-defined]
    )


async def test_intersection_never_grants_more_and_drops_no_one() -> None:
    """Property test (no extra dependency: seeded random cases plus every small case).

    For every pair of access sets and every person: the intersection's ACL lets the
    person in exactly when Jira lets them through both sides (sound: never more;
    complete: never less, when every email is visible).
    """
    rng = random.Random(16)
    people = [f"u{i}@acme.test" for i in range(4)]
    group_names = ["g0", "g1", "g2"]
    pool = [
        ANYONE,
        LOGGED_IN,
        *(user_term(p) for p in people),
        *(group_term(g) for g in group_names),
    ]
    small = [frozenset(c) for n in range(3) for c in itertools.combinations(pool, n)]
    cases = list(itertools.product(small[:40], small[:40]))
    cases += [
        (
            frozenset(rng.sample(pool, rng.randint(0, 5))),
            frozenset(rng.sample(pool, rng.randint(0, 5))),
        )
        for _ in range(1500)
    ]
    checked = 0
    for n, (a, b) in enumerate(cases):
        groups = {g: frozenset(p for p in people if rng.random() < 0.5) for g in group_names}
        if n % 7 == 0:
            groups["g1"] = frozenset()
        result = await intersect(a, b, Members(groups))
        acl = to_acl(result, "staff")
        for email in [*people, None]:
            principal = (
                Principal(user_id="anonymous")
                if email is None
                else Principal(
                    user_id=email, groups={g for g, m in groups.items() if email in m} | {"staff"}
                )
            )
            jira = _jira_allows(a, email, groups) and _jira_allows(b, email, groups)
            assert acl.allows(principal) == jira, (a, b, groups, email, result)
            checked += 1
    assert checked > 10_000
