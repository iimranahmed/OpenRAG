"""A simulated Jira Cloud site for tests (spec 016): no network, no real Jira.

Serves the REST v3 endpoints the connector uses (research.md R1-R5) from an in-memory
model through ``httpx.MockTransport``. Tests build a site with the helpers below, hand
``site.transport()`` to the connector, and read ``site.requests`` to see what was called.
"""

from __future__ import annotations

import base64
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx

URL = "https://acme.atlassian.net"
EMAIL = "bot@acme.test"
TOKEN = "s3cr3t-token-value"  # noqa: S105  (a fake; tests check it never leaks)
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def adf(text: str) -> dict[str, Any]:
    """Plain text as a one-paragraph-per-line Atlassian document."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": line}]}
            for line in text.split("\n")
        ],
    }


def jira_time(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000+0000")


@dataclass
class User:
    account_id: str
    email: str | None
    name: str
    active: bool = True


@dataclass
class Group:
    name: str
    id: str
    members: set[str] = field(default_factory=set)  # account ids


@dataclass
class Comment:
    id: str
    author: str  # account id
    text: str
    created: datetime
    visibility: dict[str, str] | None = None  # {"type": "group"|"role", "value", "identifier"}


@dataclass
class Issue:
    id: str
    key: str
    project: str
    summary: str
    description: str
    updated: datetime
    reporter: str | None = None
    assignee: str | None = None
    security: str | None = None  # level id
    comments: list[Comment] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)  # other fields, as Jira returns them
    omit: set[str] = field(default_factory=set)  # fields Jira leaves out of the response


@dataclass
class Project:
    key: str
    id: str
    style: str = "classic"
    lead: str | None = None
    grants: list[dict[str, Any]] = field(default_factory=list)  # BROWSE_PROJECTS holders
    roles: dict[str, tuple[str, list[dict[str, Any]]]] = field(
        default_factory=dict
    )  # id -> (name, actors)
    levels: dict[str, tuple[str, list[dict[str, Any]]]] = field(
        default_factory=dict
    )  # id -> (name, holders)


class FakeJira:
    def __init__(self) -> None:
        self.users: dict[str, User] = {}
        self.groups: dict[str, Group] = {}
        self.projects: dict[str, Project] = {}
        self.issues: list[Issue] = []
        self.time_zone = "UTC"
        self.admin = True
        self.browse: set[str] | None = None  # project keys the bot may browse (None: all)
        self.hidden: set[str] = set()  # issue ids search does not return to the bot
        self.comment_page = 2  # comments embedded in search results before paging
        self.search_page = 2
        self.requests: list[httpx.Request] = []
        self.failures: dict[str, list[httpx.Response]] = {}  # path prefix -> queued replies
        self._next_id = 10000
        self.add_user("bot", EMAIL, "OpenRAG Bot")

    # --- building the site ---------------------------------------------------

    def _id(self) -> str:
        self._next_id += 1
        return str(self._next_id)

    def add_user(self, account_id: str, email: str | None, name: str | None = None) -> User:
        user = User(account_id, email, name or account_id.title())
        self.users[account_id] = user
        return user

    def add_group(self, name: str, *members: str) -> Group:
        group = Group(name, f"gid-{name}", set(members))
        self.groups[name] = group
        return group

    def add_project(self, key: str, *grants: dict[str, Any], **kw: Any) -> Project:
        project = Project(key, self._id(), grants=list(grants), **kw)
        self.projects[key] = project
        return project

    def add_issue(self, project: str, summary: str, description: str = "", **kw: Any) -> Issue:
        n = sum(1 for i in self.issues if i.project == project) + 1
        kw.setdefault("updated", T0 + timedelta(minutes=len(self.issues)))
        issue = Issue(self._id(), f"{project}-{n}", project, summary, description, **kw)
        self.issues.append(issue)
        return issue

    def add_comment(self, issue: Issue, author: str, text: str, **kw: Any) -> Comment:
        comment = Comment(self._id(), author, text, kw.pop("created", issue.updated), **kw)
        issue.comments.append(comment)
        return comment

    def fail(self, path: str, *responses: httpx.Response) -> None:
        self.failures.setdefault(path, []).extend(responses)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def calls(self, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path == path]

    # --- serving --------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        for prefix, queued in self.failures.items():
            if path.startswith(prefix) and queued:
                return queued.pop(0)
        expected = "Basic " + base64.b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
        if request.headers.get("authorization") != expected:
            return httpx.Response(401, json={"errorMessages": ["Unauthorized"]})
        q = {k: v for k, v in parse_qs(urlsplit(str(request.url)).query).items()}
        one = {k: v[0] for k, v in q.items()}
        for pattern, handler in self._routes():
            m = re.fullmatch(pattern, path)
            if m:
                return handler(m, one, q)
        return httpx.Response(404, json={"errorMessages": [f"no route {path}"]})

    def _routes(self) -> list[tuple[str, Callable[..., httpx.Response]]]:
        api = "/rest/api/3"
        return [
            (f"{api}/myself", self._myself),
            (f"{api}/mypermissions", self._mypermissions),
            (f"{api}/project/([^/]+)", self._project),
            (f"{api}/project/([^/]+)/permissionscheme", self._project_scheme),
            (f"{api}/permissionscheme/([^/]+)/permission", self._scheme_grants),
            (f"{api}/project/([^/]+)/role", self._roles),
            (f"{api}/project/([^/]+)/role/([^/]+)", self._role),
            (f"{api}/project/([^/]+)/issuesecuritylevelscheme", self._security_scheme),
            (f"{api}/issuesecurityschemes/level/member", self._level_members),
            (f"{api}/search/jql", self._search),
            (f"{api}/issue/([^/]+)/comment", self._comments),
            (f"{api}/user/bulk", self._users),
            (f"{api}/group/member", self._group_members),
        ]

    def _user_json(self, account_id: str | None) -> dict[str, Any] | None:
        if account_id is None:
            return None
        u = self.users[account_id]
        out: dict[str, Any] = {"accountId": u.account_id, "displayName": u.name, "active": u.active}
        if u.email is not None:
            out["emailAddress"] = u.email
        return out

    def _myself(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        body: dict[str, Any] = {**(self._user_json("bot") or {}), "timeZone": self.time_zone}
        if "groups" in q.get("expand", ""):
            mine = [g for g in self.groups.values() if "bot" in g.members]
            body["groups"] = {
                "size": len(mine),
                "items": [{"name": g.name, "groupId": g.id} for g in mine],
            }
        return httpx.Response(200, json=body)

    def _mypermissions(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        key = q.get("projectKey")
        if key is not None and key not in self.projects:
            return httpx.Response(404, json={"errorMessages": ["No project could be found"]})
        perms: dict[str, Any] = {}
        for p in q.get("permissions", "").split(","):
            if p == "ADMINISTER":
                have = self.admin
            elif p == "BROWSE_PROJECTS":
                have = self.browse is None or key in self.browse
            else:
                have = False
            perms[p] = {"key": p, "havePermission": have}
        return httpx.Response(200, json={"permissions": perms})

    def _project_or_404(self, key: str) -> Project | httpx.Response:
        project = self.projects.get(key)
        if project is None or (self.browse is not None and key not in self.browse):
            return httpx.Response(
                404, json={"errorMessages": [f"No project could be found with key '{key}'."]}
            )
        return project

    def _project(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        p = self._project_or_404(m.group(1))
        if isinstance(p, httpx.Response):
            return p
        return httpx.Response(
            200,
            json={
                "id": p.id,
                "key": p.key,
                "style": p.style,
                "lead": self._user_json(p.lead) or {},
            },
        )

    def _project_scheme(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        p = self._project_or_404(m.group(1))
        if isinstance(p, httpx.Response):
            return p
        return httpx.Response(200, json={"id": f"ps-{p.key}", "name": f"{p.key} scheme"})

    def _scheme_grants(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        p = self.projects[m.group(1).removeprefix("ps-")]
        grants = [
            {"id": i, "holder": h, "permission": "BROWSE_PROJECTS"} for i, h in enumerate(p.grants)
        ]
        grants.append({"id": 999, "holder": {"type": "anyone"}, "permission": "CREATE_ISSUES"})
        return httpx.Response(200, json={"permissions": grants})

    def _roles(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        p = self.projects[m.group(1)]
        return httpx.Response(
            200,
            json={
                name: f"{URL}/rest/api/3/project/{p.id}/role/{rid}"
                for rid, (name, _a) in p.roles.items()
            },
        )

    def _role(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        p = self.projects[m.group(1)]
        if m.group(2) not in p.roles:
            return httpx.Response(404, json={"errorMessages": ["role not found"]})
        name, actors = p.roles[m.group(2)]
        return httpx.Response(200, json={"id": int(m.group(2)), "name": name, "actors": actors})

    def _security_scheme(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        p = self.projects[m.group(1)]
        if not p.levels:
            return httpx.Response(404, json={"errorMessages": ["No issue security scheme"]})
        levels = [{"id": lid, "name": name} for lid, (name, _h) in p.levels.items()]
        return httpx.Response(200, json={"id": f"ss-{p.key}", "levels": levels})

    def _level_members(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        p = self.projects[q["schemeId"].removeprefix("ss-")]
        _name, holders = p.levels[q["levelId"]]
        values = [
            {"id": i, "issueSecurityLevelId": q["levelId"], "holder": h}
            for i, h in enumerate(holders)
        ]
        return _page(values, q)

    def _issue_json(self, issue: Issue, fields: list[str]) -> dict[str, Any]:
        project = self.projects[issue.project]
        all_fields: dict[str, Any] = {
            "summary": issue.summary,
            "description": adf(issue.description) if issue.description else None,
            "issuetype": {"name": "Task"},
            "status": {"name": "Open"},
            "priority": {"name": "Medium"},
            "labels": [],
            "components": [],
            "reporter": self._user_json(issue.reporter),
            "assignee": self._user_json(issue.assignee),
            "created": jira_time(T0),
            "updated": jira_time(issue.updated),
            "security": (
                {"id": issue.security, "name": project.levels[issue.security][0]}
                if issue.security in project.levels
                else ({"id": issue.security, "name": "?"} if issue.security else None)
            ),
            "issuelinks": [],
            "parent": None,
            "subtasks": [],
            "attachment": [],
            "project": {"id": project.id, "key": project.key},
            "comment": {
                "comments": [self._comment_json(c) for c in issue.comments[: self.comment_page]],
                "total": len(issue.comments),
                "startAt": 0,
                "maxResults": self.comment_page,
            },
            **issue.extra,
        }
        wanted = set(fields)
        return {
            "id": issue.id,
            "key": issue.key,
            "fields": {
                k: v
                for k, v in all_fields.items()
                if ("*all" in wanted or k in wanted) and k not in issue.omit
            },
        }

    def _comment_json(self, c: Comment) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": c.id,
            "author": self._user_json(c.author),
            "body": adf(c.text),
            "created": jira_time(c.created),
            "updated": jira_time(c.created),
        }
        if c.visibility:
            out["visibility"] = c.visibility
        return out

    def _search(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        jql = q["jql"]
        keys = re.findall(r'"([A-Z][A-Z0-9_]+)"', jql.split(" AND ")[0])
        since = re.search(r'updated >= "([^"]+)"', jql)
        tz = ZoneInfo(self.time_zone)
        hits = [i for i in self.issues if i.project in keys and i.id not in self.hidden]
        if since:
            cut = datetime.strptime(since.group(1), "%Y/%m/%d %H:%M").replace(tzinfo=tz)
            hits = [i for i in hits if i.updated >= cut]
        hits.sort(key=lambda i: (i.updated, i.key))
        start = int(q.get("nextPageToken", "0"))
        size = min(int(q.get("maxResults", "50")), self.search_page)
        page = hits[start : start + size]
        body: dict[str, Any] = {
            "issues": [self._issue_json(i, q.get("fields", "").split(",")) for i in page]
        }
        if start + size < len(hits):
            body["nextPageToken"] = str(start + size)
        else:
            body["isLast"] = True
        return httpx.Response(200, json=body)

    def _comments(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        issue = next(i for i in self.issues if m.group(1) in (i.id, i.key))
        start = int(q.get("startAt", "0"))
        size = int(q.get("maxResults", "50"))
        page = issue.comments[start : start + size]
        return httpx.Response(
            200,
            json={
                "comments": [self._comment_json(c) for c in page],
                "startAt": start,
                "maxResults": size,
                "total": len(issue.comments),
            },
        )

    def _users(
        self, m: re.Match[str], q: dict[str, str], multi: dict[str, list[str]]
    ) -> httpx.Response:
        ids = multi.get("accountId", [])
        values = [self._user_json(a) for a in ids if a in self.users]
        return _page(values, q, size_cap=200)

    def _group_members(self, m: re.Match[str], q: dict[str, str], _: Any) -> httpx.Response:
        group = next(
            (
                g
                for g in self.groups.values()
                if g.id == q.get("groupId") or g.name == q.get("groupname")
            ),
            None,
        )
        if group is None:
            return httpx.Response(404, json={"errorMessages": ["group not found"]})
        members = [
            self._user_json(a)
            for a in sorted(group.members)
            if self.users[a].active or q.get("includeInactiveUsers") == "true"
        ]
        return _page(members, q, size_cap=2)


def _page(values: list[Any], q: dict[str, str], size_cap: int = 50) -> httpx.Response:
    start = int(q.get("startAt", "0"))
    size = min(int(q.get("maxResults", "50")), size_cap)
    page = values[start : start + size]
    return httpx.Response(
        200,
        json={
            "values": page,
            "startAt": start,
            "maxResults": size,
            "total": len(values),
            "isLast": start + size >= len(values),
        },
    )


# --- holder shortcuts (permission scheme / security level members) -----------------


def anyone() -> dict[str, Any]:
    return {"type": "anyone"}


def logged_in() -> dict[str, Any]:
    return {"type": "applicationRole"}


def app_role(name: str) -> dict[str, Any]:
    return {"type": "applicationRole", "parameter": name}


def group(name: str) -> dict[str, Any]:
    return {"type": "group", "parameter": name, "value": f"gid-{name}"}


def user(account_id: str) -> dict[str, Any]:
    return {"type": "user", "parameter": account_id, "value": account_id}


def role(role_id: str) -> dict[str, Any]:
    return {"type": "projectRole", "parameter": role_id, "value": role_id}


def holder(kind: str, parameter: str | None = None) -> dict[str, Any]:
    return {"type": kind} if parameter is None else {"type": kind, "parameter": parameter}


def user_actor(account_id: str) -> dict[str, Any]:
    return {"type": "atlassian-user-role-actor", "actorUser": {"accountId": account_id}}


def group_actor(name: str) -> dict[str, Any]:
    return {
        "type": "atlassian-group-role-actor",
        "actorGroup": {"name": name, "displayName": name, "groupId": f"gid-{name}"},
    }
