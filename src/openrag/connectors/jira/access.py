"""Who may see a Jira item, as OpenRAG access terms (spec 016, data-model.md).

Security-critical. Jira's rules are turned into a set of terms meaning "any of these"
(which is what an OpenRAG ``ACL`` can express, ADR 0002). Two rules must never widen
what Jira allows:

- a permission holder that cannot be turned into concrete users or groups raises
  ``Unresolved`` (the caller skips and reports the item) instead of being guessed;
- "both must hold" conditions (project browse AND security level, issue AND comment
  visibility) go through ``intersect``, whose result only lets in people both sides
  let in. A property test checks this against a reference model of Jira.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from openrag.core.models import ACL


class Kind(StrEnum):
    ANYONE = "anyone"  # anonymous access: public
    LOGGED_IN = "logged_in"  # any logged-in user of the site: the configured group
    USER = "user"  # value: email, lower-cased
    GROUP = "group"  # value: Jira group name, as-is


@dataclass(frozen=True, order=True)
class Term:
    kind: Kind
    value: str = ""


ANYONE = Term(Kind.ANYONE)
LOGGED_IN = Term(Kind.LOGGED_IN)

AccessSet = frozenset[Term]


def user_term(email: str) -> Term:
    return Term(Kind.USER, email.strip().lower())


def group_term(name: str) -> Term:
    return Term(Kind.GROUP, name)


class Unresolved(Exception):  # noqa: N818  (a condition, not an error of ours)
    """A permission holder that cannot be mapped to OpenRAG users or groups."""


@dataclass
class HolderContext:
    """What resolving a holder needs, already fetched (resolution itself does no I/O)."""

    logged_in_group: str | None
    email: Callable[[str], str | None]  # account id -> email (None: not visible)
    roles: Mapping[str, AccessSet]  # project role id -> its actors as terms
    lead: str | None  # project lead's account id


def _users(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [
        u["accountId"] for u in items if isinstance(u, dict) and isinstance(u.get("accountId"), str)
    ]


def _groups(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [g["name"] for g in items if isinstance(g, dict) and isinstance(g.get("name"), str)]


def _user_terms(account_ids: Iterable[str], ctx: HolderContext) -> AccessSet:
    emails = (ctx.email(a) for a in account_ids)
    return frozenset(user_term(e) for e in emails if e)  # hidden email: dropped (narrower)


def resolve_holder(
    holder: Mapping[str, Any], ctx: HolderContext, issue: Mapping[str, Any] | None
) -> AccessSet:
    """Terms for one grant holder (research R3 table). ``issue`` is the issue's fields;
    per-issue holders give no one when it is None (used for project-level checks)."""
    kind = holder.get("type")
    parameter = holder.get("parameter")
    if kind == "anyone":
        return frozenset({ANYONE})
    if kind == "applicationRole":
        if parameter:
            raise Unresolved(f"applicationRole {parameter}")
        if not ctx.logged_in_group:
            raise Unresolved("applicationRole (any logged-in user): set options.logged_in_group")
        return frozenset({LOGGED_IN})
    if kind == "group":
        details = holder.get("group")
        name = details.get("name") if isinstance(details, dict) else parameter
        if not isinstance(name, str) or not name:
            raise Unresolved("group without a name")
        return frozenset({group_term(name)})
    if kind == "user":
        account = parameter or holder.get("value")
        if not isinstance(account, str):
            raise Unresolved("user without an account id")
        return _user_terms([account], ctx)
    if kind == "projectRole":
        role = str(parameter or holder.get("value") or "")
        if role not in ctx.roles:
            raise Unresolved(f"projectRole {role}")
        return ctx.roles[role]
    if kind == "projectLead":
        return _user_terms([ctx.lead] if ctx.lead else [], ctx)
    if kind in ("reporter", "assignee"):
        return _user_terms(_users(issue.get(kind)) if issue else [], ctx)
    if kind in ("userCustomField", "groupCustomField"):
        if not isinstance(parameter, str) or not parameter:
            raise Unresolved(f"{kind} without a field")
        if issue is None:
            return frozenset()
        if kind == "userCustomField":
            return _user_terms(_users(issue.get(parameter)), ctx)
        return frozenset(group_term(g) for g in _groups(issue.get(parameter)))
    raise Unresolved(f"{kind}" + (f" {parameter}" if parameter else ""))


def resolve_all(
    holders: Iterable[Mapping[str, Any]], ctx: HolderContext, issue: Mapping[str, Any] | None
) -> AccessSet:
    """Union of the holders' terms; any unresolvable holder makes the whole set unresolved."""
    terms: set[Term] = set()
    for holder in holders:
        terms |= resolve_holder(holder, ctx, issue)
    return frozenset(terms)


Members = Callable[[str], Awaitable[frozenset[str]]]  # group name -> member emails


async def intersect(a: AccessSet, b: AccessSet, members: Members) -> AccessSet:
    """People allowed by both ``a`` and ``b`` (data-model.md, Intersection rule)."""
    if ANYONE in a:
        return b
    if ANYONE in b:
        return a
    # Every named user and every group member is a logged-in user of the site.
    if LOGGED_IN in a:
        return b
    if LOGGED_IN in b:
        return a
    common = a & b
    result = set(common)
    for side, other in ((a, b), (b, a)):
        other_groups = [t for t in other if t.kind is Kind.GROUP and t not in common]
        for term in side:
            if term.kind is Kind.USER and term not in common:
                for g in other_groups:
                    if term.value in await members(g.value):
                        result.add(term)
                        break
    for g in (t for t in a if t.kind is Kind.GROUP and t not in common):
        for h in (t for t in b if t.kind is Kind.GROUP and t not in common):
            shared = await members(g.value) & await members(h.value)
            result |= {user_term(e) for e in shared}
    return frozenset(result)


def to_acl(terms: AccessSet, logged_in_group: str | None) -> ACL:
    groups = {t.value for t in terms if t.kind is Kind.GROUP}
    if LOGGED_IN in terms:
        if not logged_in_group:
            raise ValueError("a logged-in grant needs options.logged_in_group")
        groups.add(logged_in_group)
    return ACL(
        public=ANYONE in terms,
        users={t.value for t in terms if t.kind is Kind.USER},
        groups=groups,
    )
