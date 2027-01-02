"""Jira Cloud connector with permission mirroring (spec 016, issue #7).

Indexes the issues (fields, description, comments) of company-managed projects and
gives every document the access Jira gives it: the project's browse grants, narrowed
by the issue's security level; comments restricted to a role or group get their own,
narrower document. Anything whose access cannot be worked out exactly is skipped and
reported, and any earlier copy of it is withdrawn (FR-009, FR-009a). See research.md
for the endpoints and data-model.md for the rules.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from openrag.connectors.atlassian.client import (
    AtlassianClient,
    HTTPStatusError,
    RetriesExhausted,
)
from openrag.connectors.atlassian.identity import IdentityResolver
from openrag.connectors.errors import SourceUnavailable
from openrag.connectors.jira.access import (
    AccessSet,
    Unresolved,
    group_term,
    intersect,
    resolve_all,
    to_acl,
)
from openrag.connectors.jira.documents import (
    comment_document,
    comment_documents,
    comment_id,
    issue_document,
    parse_time,
    project_documents,
    withdrawal,
)
from openrag.connectors.jira.permissions import (
    ProjectPermissions,
    SyncAccount,
    fingerprint,
    load_project,
)
from openrag.connectors.registry import register
from openrag.core.config import JiraAuth, JiraOptions, SourceConfig
from openrag.core.models import Document, SkippedFile, SourceType

log = logging.getLogger(__name__)

API = "/rest/api/3"
OVERLAP = timedelta(minutes=5)  # JQL minute precision + search index lag (research R6)
ISSUE_FIELDS = [
    "summary",
    "description",
    "issuetype",
    "status",
    "priority",
    "labels",
    "components",
    "reporter",
    "assignee",
    "created",
    "updated",
    "security",
    "issuelinks",
    "parent",
    "subtasks",
    "attachment",
    "comment",
    "project",
]


@dataclass
class Cursor:
    """``<ISO UTC>|perm=<sha256>|exp=<base64url JSON [[group, id]...]>`` (data-model.md)."""

    updated: datetime | None
    perm: str
    expanded: dict[str, str | None] = field(default_factory=dict)

    def __str__(self) -> str:
        when = self.updated.strftime("%Y-%m-%dT%H:%M:%SZ") if self.updated else ""
        groups = json.dumps(sorted([name, gid] for name, gid in self.expanded.items()))
        exp = base64.urlsafe_b64encode(groups.encode()).decode().rstrip("=")
        return f"{when}|perm={self.perm}|exp={exp}"

    @classmethod
    def parse(cls, text: str | None) -> Cursor | None:
        """Anything unreadable counts as no cursor: the next sync is a full one."""
        if not text:
            return None
        try:
            when, perm, exp = text.split("|")
            if not perm.startswith("perm=") or not exp.startswith("exp="):
                return None
            raw = exp[4:]
            pairs = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))) if raw else []
            expanded = {str(name): (str(gid) if gid else None) for name, gid in pairs}
            updated = (
                datetime.strptime(when, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) if when else None
            )
        except (ValueError, TypeError, binascii.Error, json.JSONDecodeError):
            return None
        return cls(updated, perm[5:], expanded)


def _jql_date(when: datetime, time_zone: str | None) -> str:
    """JQL reads dates in the account's time zone, to the minute (research R6)."""
    try:
        zone = ZoneInfo(time_zone or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        zone, when = ZoneInfo("UTC"), when - timedelta(hours=26)  # unknown zone: look further back
    return (when - OVERLAP).astimezone(zone).strftime("%Y/%m/%d %H:%M")


def _quoted(keys: list[str]) -> str:
    return ", ".join(f'"{k}"' for k in keys)


@register(SourceType.JIRA)
class JiraConnector:
    # Seams for tests (a fake Jira transport, no real waiting); production leaves them.
    transport: httpx.AsyncBaseTransport | None = None
    sleep: Callable[[float], Awaitable[None]] = staticmethod(asyncio.sleep)

    def __init__(self, config: SourceConfig) -> None:
        self.name = config.name
        self.config = config
        self.options = JiraOptions.model_validate(config.options)
        self.auth = JiraAuth.model_validate(config.auth)
        self._cursor: str | None = None
        self._skipped: list[SkippedFile] = []

    def cursor(self) -> str | None:
        return self._cursor

    def skipped(self) -> list[SkippedFile]:
        return list(self._skipped)

    def _unavailable(self, reason: str) -> SourceUnavailable:
        return SourceUnavailable(self.name, self.options.url, reason)

    async def fetch(self, since: str | None = None) -> AsyncIterator[Document]:
        self._cursor = None
        self._skipped = []
        token = os.environ.get(self.auth.secret_ref, "").strip()
        if not token:
            raise self._unavailable(
                f"environment variable {self.auth.secret_ref} is not set (the Jira API token)"
            )
        client = AtlassianClient(
            self.options.url, self.auth.email, token, transport=self.transport, sleep=self.sleep
        )
        async with client:
            run = _Run(self, client)
            try:
                await run.start()
            except RetriesExhausted as exc:
                raise self._unavailable(f"is not reachable: {exc.cause}") from None
            except HTTPStatusError as exc:
                raise self._unavailable(f"returned HTTP {exc.status} for {exc.path}") from None
            try:
                async for document in run.documents(Cursor.parse(since)):
                    yield document
            except RetriesExhausted as exc:
                raise self._unavailable(
                    f"stopped responding after {exc.attempts} attempts ({exc.cause}); "
                    "documents synced so far are kept and the next sync resumes "
                    "from the last cursor"
                ) from None
            except HTTPStatusError as exc:
                raise self._unavailable(f"returned HTTP {exc.status} for {exc.path}") from None
            self._cursor = str(run.cursor)
            if run.identity.hidden_count:
                log.info(
                    "source %s: %d accounts have no visible email; grants to them individually "
                    "were dropped (they keep access through groups)",
                    self.name,
                    run.identity.hidden_count,
                )


class _Run:
    """State of one sync."""

    def __init__(self, conn: JiraConnector, client: AtlassianClient) -> None:
        self.conn = conn
        self.name = conn.name
        self.options = conn.options
        self.client = client
        self.identity = IdentityResolver(client)
        self.time_zone: str | None = None
        self.projects: dict[str, ProjectPermissions] = {}
        self.unreadable: dict[str, str] = {}  # configured projects the account can't read
        self.group_ids: dict[str, str | None] = {}
        self.used: dict[str, str | None] = {}  # groups expanded by the intersection rule
        self.cursor: Cursor | None = None

    # --- before anything is written (FR-012, FR-017) ---------------------------------

    async def start(self) -> None:
        try:
            me = await self.client.get_json(f"{API}/myself", {"expand": "groups"})
        except HTTPStatusError as exc:
            if exc.status in (401, 403):
                raise self.conn._unavailable(
                    f"rejected the credentials for {self.conn.auth.email}: "
                    "check auth.email and the API token"
                ) from None
            raise
        self.time_zone = me.get("timeZone") if isinstance(me, dict) else None
        groups = ((me.get("groups") or {}).get("items") or []) if isinstance(me, dict) else []
        account = SyncAccount(
            account_id=str(me.get("accountId")) if isinstance(me, dict) else "",
            email=self.conn.auth.email,
            groups=frozenset(g["name"] for g in groups if isinstance(g.get("name"), str)),
        )
        admin = await self.client.get_json(f"{API}/mypermissions", {"permissions": "ADMINISTER"})
        if not admin["permissions"]["ADMINISTER"]["havePermission"]:
            raise self.conn._unavailable(
                'the account needs the "Administer Jira" global permission to read '
                "permission schemes and issue security levels"
            )
        for key in self.options.projects:
            # Skipped, not fatal: the other projects still sync, and whatever was indexed
            # from this one is withdrawn (it may have been wider than Jira is now).
            missing = "the project does not exist or the account cannot browse it"
            try:
                project = await self.client.get_json(f"{API}/project/{key}")
                browse = await self.client.get_json(
                    f"{API}/mypermissions", {"projectKey": key, "permissions": "BROWSE_PROJECTS"}
                )
            except HTTPStatusError as exc:
                if exc.status != 404:
                    raise
                self.unreadable[key] = missing
                continue
            if not browse["permissions"]["BROWSE_PROJECTS"]["havePermission"]:
                self.unreadable[key] = missing
                continue
            if project.get("style", "classic") != "classic":
                raise self.conn._unavailable(
                    f"project {key} is team-managed; only company-managed projects are "
                    "supported yet"
                )
            perms = await load_project(
                self.client, self.identity, key, project, self.options.logged_in_group, account
            )
            self.projects[key] = perms
            self._note_group_ids(perms.browse)
            for holders in perms.levels.values():
                self._note_group_ids(holders)

    def _note_group_ids(self, holders: list[dict[str, Any]]) -> None:
        for h in holders:
            if h.get("type") == "group" and isinstance(h.get("value"), str):
                name = (h.get("group") or {}).get("name") or h.get("parameter")
                if isinstance(name, str):
                    self.group_ids.setdefault(name, h["value"])

    async def members(self, name: str) -> frozenset[str]:
        self.used[name] = self.group_ids.get(name)
        return await self.identity.group_members(name, self.group_ids.get(name))

    async def _expanded_members(self, groups: dict[str, str | None]) -> dict[str, frozenset[str]]:
        return {n: await self.identity.group_members(n, gid) for n, gid in groups.items()}

    # --- the sync ----------------------------------------------------------------------

    def _skip(self, path: str, why: str, reason: str = "permission_unresolved") -> None:
        log.warning("source %s: skipped %s (%s: %s)", self.name, path, reason, why)
        self.conn._skipped.append(SkippedFile(path=path, reason=reason))  # type: ignore[arg-type]

    async def documents(self, previous: Cursor | None) -> AsyncIterator[Document]:
        lig = self.options.logged_in_group
        projects = list(self.projects.values())
        old_groups = dict(previous.expanded) if previous else {}
        for name, gid in old_groups.items():
            self.group_ids.setdefault(name, gid)
        perm_now = fingerprint(projects, await self._expanded_members(old_groups), lig)
        incremental = bool(previous and previous.updated and previous.perm == perm_now)
        if previous and previous.perm != perm_now:
            log.info("source %s: Jira permissions changed; re-indexing every issue", self.name)

        latest = previous.updated if incremental and previous else None
        for key, why in self.unreadable.items():
            self._skip(key, why, "unreadable")
            yield self._withdraw_project(key)
        for perms in projects:
            if perms.unresolved:
                self._skip(perms.key, perms.unresolved)
                yield self._withdraw_project(perms.key)
        keys = [p.key for p in projects if not p.unresolved]
        if keys:
            jql = f"project in ({_quoted(keys)})"
            if incremental and previous and previous.updated:
                jql += f' AND updated >= "{_jql_date(previous.updated, self.time_zone)}"'
            custom = sorted({f for p in projects for f in p.custom_fields()})
            params: dict[str, str | int] = {
                "jql": f"{jql} ORDER BY updated ASC, key ASC",
                "fields": ",".join([*ISSUE_FIELDS, *custom]),
                "maxResults": 100,
            }
            async for issue in self.client.paginate_token(f"{API}/search/jql", params, "issues"):
                async for doc in self._issue(issue):
                    yield doc
                when = parse_time((issue.get("fields") or {}).get("updated"))
                if when and (latest is None or when > latest):
                    latest = when

        groups = {**(old_groups if incremental else {}), **self.used}
        self.cursor = Cursor(
            latest, fingerprint(projects, await self._expanded_members(groups), lig), groups
        )

    def _withdraw_project(self, key: str) -> Document:
        """Every document indexed from the project, found in the stores rather than by
        searching Jira: the account may no longer see all (or any) of its issues."""
        doc_id = f"{self.name}:project/{key}"
        return withdrawal(self.name, doc_id, project_documents(self.name, key))

    async def _comments(self, issue: dict[str, Any]) -> list[dict[str, Any]]:
        page = (issue.get("fields") or {}).get("comment") or {}
        comments = [c for c in page.get("comments") or [] if isinstance(c, dict)]
        if int(page.get("total") or 0) > len(comments):
            comments = [
                c
                async for c in self.client.paginate_start_at(
                    f"{API}/issue/{issue['id']}/comment", {}, items_key="comments", page_size=100
                )
            ]
        return comments

    async def _access(self, perms: ProjectPermissions, fields: dict[str, Any]) -> AccessSet:
        accounts = []
        for value in [
            fields.get("reporter"),
            fields.get("assignee"),
            *(fields.get(f) for f in perms.custom_fields()),
        ]:
            for user in value if isinstance(value, list) else [value]:
                if isinstance(user, dict) and isinstance(user.get("accountId"), str):
                    self.identity.remember(user)
                    accounts.append(user["accountId"])
        await self.identity.resolve_emails(accounts)
        ctx = perms.context(self.identity, self.options.logged_in_group)
        access = resolve_all(perms.browse, ctx, fields)
        if "security" not in fields:
            if perms.scheme_id is not None:  # can't tell whether a level narrows it
                raise Unresolved("security field missing")
            return access
        level = fields["security"]
        if level is None:
            return access
        if not isinstance(level, dict) or level.get("id") is None:
            raise Unresolved(f"security field not understood ({type(level).__name__})")
        holders = perms.levels.get(str(level["id"]))
        if holders is None:
            raise Unresolved(f"security level {level.get('name') or level['id']}")
        self._note_group_ids(holders)
        return await intersect(access, resolve_all(holders, ctx, fields), self.members)

    def _visibility(self, perms: ProjectPermissions, visibility: dict[str, Any]) -> AccessSet:
        kind, value = visibility.get("type"), visibility.get("value")
        if kind == "group" and isinstance(value, str) and value:
            if isinstance(visibility.get("identifier"), str):
                self.group_ids.setdefault(value, visibility["identifier"])
            return frozenset({group_term(value)})
        if kind == "role":
            role_id = str(visibility.get("identifier") or perms.role_names.get(str(value)) or "")
            if role_id in perms.roles:
                return perms.roles[role_id]
            raise Unresolved(f"role {value}")
        raise Unresolved(f"comment visibility {kind}")

    async def _issue(self, issue: dict[str, Any]) -> AsyncIterator[Document]:
        key = str(issue.get("key"))
        issue_doc_id = f"{self.name}:{issue.get('id')}"
        fields = issue.get("fields") or {}
        perms = self.projects.get(
            str((fields.get("project") or {}).get("key") or key.rsplit("-", 1)[0])
        )
        try:
            comments = await self._comments(issue)
        except HTTPStatusError as exc:
            if exc.status != 404:
                raise
            self._skip(key, f"comments returned HTTP {exc.status}", "unreadable")
            yield withdrawal(self.name, issue_doc_id, comment_documents(self.name, issue))
            return
        try:
            if perms is None:
                raise Unresolved("issue outside the configured projects")
            access = await self._access(perms, fields)
        except Unresolved as exc:
            self._skip(key, str(exc))
            access = frozenset()
        if not access:  # unresolved, or no one may see it: remove any earlier copy
            yield withdrawal(self.name, issue_doc_id, comment_documents(self.name, issue))
            return
        assert perms is not None
        shared: list[dict[str, Any]] = []
        separate: list[Document] = []
        lig = self.options.logged_in_group
        for c in comments:
            if not c.get("visibility"):
                shared.append(c)
                continue
            cid = comment_id(self.name, issue, c)
            try:
                narrowed = await intersect(
                    access, self._visibility(perms, c["visibility"]), self.members
                )
            except Unresolved as exc:
                self._skip(f"{key} comment {c.get('id')}", str(exc))
                separate.append(withdrawal(self.name, cid))
                continue
            if narrowed == access:
                # Folded into the issue: an earlier separate copy may be wider than the
                # issue now is (it was narrowed, or the comment's role changed).
                shared.append(c)
                separate.append(withdrawal(self.name, cid))
            elif not narrowed:
                separate.append(withdrawal(self.name, cid))
            else:
                separate.append(
                    comment_document(self.name, self.options.url, issue, c, to_acl(narrowed, lig))
                )
        try:
            doc = issue_document(self.name, self.options.url, issue, shared, to_acl(access, lig))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            self._skip(key, type(exc).__name__, "unreadable")
            doc = withdrawal(self.name, issue_doc_id, comment_documents(self.name, issue))
        yield doc  # replaces every separate comment document; those still due follow
        for d in separate:
            yield d
