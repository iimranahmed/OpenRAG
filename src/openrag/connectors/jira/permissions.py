"""A Jira project's permission settings, read once per sync (spec 016, research R3, R4, R6).

Loads what decides who can browse the project's issues: the permission scheme's
BROWSE_PROJECTS grants, every project role's actors, and the issue security levels
with their members. Per-issue values (reporter, assignee, custom fields) are read from
each issue later. ``fingerprint`` summarises everything here (plus the members of the
groups the intersection rule expanded) so a change forces a full re-index.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from openrag.connectors.atlassian.client import AtlassianClient, HTTPStatusError
from openrag.connectors.atlassian.identity import IdentityResolver
from openrag.connectors.jira.access import (
    AccessSet,
    HolderContext,
    Unresolved,
    group_term,
    resolve_all,
    user_term,
)

API = "/rest/api/3"


@dataclass(frozen=True)
class SyncAccount:
    """The account the connector signs in as; Jira shows it only what it may see."""

    account_id: str
    email: str
    groups: frozenset[str]


def _includes(
    holder: dict[str, Any],
    me: SyncAccount,
    lead: str | None,
    actors: dict[str, list[dict[str, Any]]],
) -> bool:
    """Whether a level holder is sure to include the sync account on every issue.
    Per-issue holders (reporter, assignee, fields) are not: on other issues Jira hides
    the issue from the connector, which could then never re-index or withdraw it."""
    kind, parameter = holder.get("type"), holder.get("parameter") or holder.get("value")
    if kind in ("anyone", "applicationRole"):
        return True  # the sync account is a logged-in user of the site
    if kind == "group":
        details = holder.get("group")
        name = details.get("name") if isinstance(details, dict) else holder.get("parameter")
        return name in me.groups
    if kind == "user":
        return parameter == me.account_id
    if kind == "projectLead":
        return lead == me.account_id
    if kind == "projectRole":
        for actor in actors.get(str(parameter), []):
            user, group = actor.get("actorUser"), actor.get("actorGroup")
            if isinstance(user, dict) and user.get("accountId") == me.account_id:
                return True
            if isinstance(group, dict) and group.get("name") in me.groups:
                return True
    return False


@dataclass
class ProjectPermissions:
    key: str
    id: str
    lead: str | None
    browse: list[dict[str, Any]]  # BROWSE_PROJECTS holders
    roles: dict[str, AccessSet] = field(default_factory=dict)  # role id -> actors
    role_names: dict[str, str] = field(default_factory=dict)  # role name -> id
    unresolved_roles: dict[str, str] = field(default_factory=dict)  # role id -> why
    scheme_id: str | None = None  # issue security scheme
    levels: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # level id -> holders
    unresolved: str | None = None  # set when the project's browse grants can't be resolved
    # Project-level accounts (user grants, level users, lead) -> email; None when hidden
    # or deactivated. In the fingerprint: deactivating someone changes no issue.
    accounts: dict[str, str | None] = field(default_factory=dict)

    def context(self, identity: IdentityResolver, logged_in_group: str | None) -> HolderContext:
        return HolderContext(
            logged_in_group=logged_in_group,
            email=identity.email,
            roles=self.roles,
            lead=self.lead,
        )

    def custom_fields(self) -> set[str]:
        """Issue fields the grants and levels refer to (user/group custom fields)."""
        holders = [*self.browse, *(h for hs in self.levels.values() for h in hs)]
        return {
            h["parameter"]
            for h in holders
            if h.get("type") in ("userCustomField", "groupCustomField")
            and isinstance(h.get("parameter"), str)
        }

    def snapshot(self) -> dict[str, Any]:
        def holders(hs: list[dict[str, Any]]) -> list[list[str]]:
            return sorted(
                [str(h.get("type")), str(h.get("parameter") or h.get("value") or "")] for h in hs
            )

        return {
            "key": self.key,
            "lead": self.lead,
            "browse": holders(self.browse),
            "roles": {rid: sorted(map(str, terms)) for rid, terms in sorted(self.roles.items())},
            "role_names": dict(sorted(self.role_names.items())),
            "unresolved_roles": dict(sorted(self.unresolved_roles.items())),
            "levels": {lid: holders(hs) for lid, hs in sorted(self.levels.items())},
            "unresolved": self.unresolved,  # e.g. the sync account joins a level's group
            "accounts": dict(sorted(self.accounts.items())),
        }


def _account_ids(holders: list[dict[str, Any]]) -> list[str]:
    return [
        str(h.get("parameter") or h.get("value"))
        for h in holders
        if h.get("type") == "user" and (h.get("parameter") or h.get("value"))
    ]


async def load_project(
    client: AtlassianClient,
    identity: IdentityResolver,
    key: str,
    project: dict[str, Any],
    logged_in_group: str | None,
    me: SyncAccount,
) -> ProjectPermissions:
    lead = (project.get("lead") or {}).get("accountId")
    scheme = await client.get_json(f"{API}/project/{key}/permissionscheme")
    grants = await client.get_json(f"{API}/permissionscheme/{scheme['id']}/permission")
    browse = [
        g["holder"]
        for g in grants.get("permissions") or []
        if g.get("permission") == "BROWSE_PROJECTS" and isinstance(g.get("holder"), dict)
    ]
    perms = ProjectPermissions(key=key, id=str(project.get("id")), lead=lead, browse=browse)

    # Every role, not only those the grants name: comment visibility can name any role,
    # and role membership is part of the fingerprint (research R6).
    role_urls = await client.get_json(f"{API}/project/{key}/role")
    actors_by_role: dict[str, list[dict[str, Any]]] = {}
    for name, url in sorted((role_urls or {}).items()):
        role_id = str(url).rstrip("/").rsplit("/", 1)[-1]
        perms.role_names[name] = role_id
        role = await client.get_json(f"{API}/project/{key}/role/{role_id}")
        actors_by_role[role_id] = list(role.get("actors") or [])

    try:
        security = await client.get_json(f"{API}/project/{key}/issuesecuritylevelscheme")
    except HTTPStatusError as exc:
        if exc.status != 404:
            raise
        security = None  # no issue security scheme
    hiding: list[str] = []  # levels that hide their issues from the sync account
    if security:
        perms.scheme_id = str(security["id"])
        for level in security.get("levels") or []:
            level_id = str(level["id"])
            perms.levels[level_id] = [
                m["holder"]
                async for m in client.paginate_start_at(
                    f"{API}/issuesecurityschemes/level/member",
                    {"schemeId": perms.scheme_id, "levelId": level_id},
                )
                if isinstance(m, dict) and isinstance(m.get("holder"), dict)
            ]
            if not any(_includes(h, me, lead, actors_by_role) for h in perms.levels[level_id]):
                hiding.append(str(level.get("name") or level_id))

    accounts = [*_account_ids(browse), *(lead and [lead] or [])]
    for actors in actors_by_role.values():
        accounts += [
            a["actorUser"]["accountId"]
            for a in actors
            if isinstance(a.get("actorUser"), dict) and "accountId" in a["actorUser"]
        ]
    for holders in perms.levels.values():
        accounts += _account_ids(holders)
    await identity.resolve_emails(accounts)
    perms.accounts = {a: identity.email(a) for a in accounts}

    for role_id, actors in actors_by_role.items():
        terms = set()
        try:
            for actor in actors:
                if isinstance(actor.get("actorUser"), dict):
                    email = identity.email(str(actor["actorUser"].get("accountId")))
                    if email:
                        terms.add(user_term(email))
                elif isinstance(actor.get("actorGroup"), dict) and actor["actorGroup"].get("name"):
                    terms.add(group_term(str(actor["actorGroup"]["name"])))
                else:
                    raise Unresolved(f"role actor {actor.get('type')}")
        except Unresolved as exc:
            perms.unresolved_roles[role_id] = str(exc)
            continue
        perms.roles[role_id] = frozenset(terms)

    try:  # project-level check: per-issue holders count as no one here
        resolve_all(browse, perms.context(identity, logged_in_group), None)
    except Unresolved as exc:
        perms.unresolved = str(exc)
    if hiding and not perms.unresolved:
        # Its issues vanish from the connector's search: they could keep an old, wider
        # copy forever. Fail closed for the whole project until the account is added.
        perms.unresolved = (
            f"security level {', '.join(hiding)} does not include the sync account "
            f"{me.email}; add the account to every level of the project's scheme"
        )
    return perms


def fingerprint(
    projects: list[ProjectPermissions],
    expanded: dict[str, frozenset[str]],
    logged_in_group: str | None,
) -> str:
    """SHA-256 of everything that decides access apart from per-issue values."""
    canonical = json.dumps(
        {
            "projects": [p.snapshot() for p in sorted(projects, key=lambda p: p.key)],
            "expanded": {g: sorted(m) for g, m in sorted(expanded.items())},
            "logged_in_group": logged_in_group,
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
