"""Who is who on an Atlassian site (spec 016, research R4, R5).

Users are matched to OpenRAG users by email address (lower-cased); a user whose email
the site does not reveal has no email here, so grants to them individually are
dropped (that only ever narrows access) and counted. A deactivated account has no
email here either: Jira gives it no access, so neither does OpenRAG. Group members are fetched when
the intersection rule needs them, once per group per sync.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from openrag.connectors.atlassian.client import AtlassianClient, HTTPStatusError

_BULK = 200


def _active(user: Any) -> bool:
    """Jira marks deactivated accounts ``"active": false``; absent means active."""
    return not (isinstance(user, dict) and user.get("active") is False)


def _email(user: Any) -> str | None:
    email = user.get("emailAddress") if isinstance(user, dict) else None
    return email.strip().lower() if isinstance(email, str) and email.strip() else None


class IdentityResolver:
    def __init__(self, client: AtlassianClient) -> None:
        self._client = client
        self._emails: dict[str, str | None] = {}
        self._inactive: set[str] = set()
        self._members: dict[str, frozenset[str]] = {}
        self.expanded: dict[str, str | None] = {}  # group name -> group id, as fetched

    @property
    def hidden_count(self) -> int:
        """Distinct active accounts seen this sync whose email is not visible."""
        return sum(1 for a, e in self._emails.items() if e is None and a not in self._inactive)

    def _note_active(self, user: Any) -> None:
        if not _active(user):
            self._inactive.add(user["accountId"])

    def remember(self, user: Any) -> None:
        """Record a user object the site already returned (e.g. an issue's reporter)."""
        if isinstance(user, dict) and isinstance(user.get("accountId"), str):
            account = user["accountId"]
            self._note_active(user)
            if _email(user) is not None or account not in self._emails:
                self._emails.setdefault(account, _email(user))

    async def resolve_emails(self, account_ids: Iterable[str]) -> None:
        missing = sorted({a for a in account_ids if a not in self._emails})
        for i in range(0, len(missing), _BULK):
            batch = missing[i : i + _BULK]
            found: dict[str, str | None] = {}
            async for user in self._client.paginate_start_at(
                "/rest/api/3/user/bulk", {"accountId": batch}, page_size=_BULK
            ):
                if isinstance(user, dict) and isinstance(user.get("accountId"), str):
                    found[user["accountId"]] = _email(user)
                    self._note_active(user)
            for account in batch:
                self._emails[account] = found.get(account)

    def email(self, account_id: str) -> str | None:
        """The email of an account already resolved this sync (None: not visible, or the
        account is deactivated)."""
        email = self._emails[account_id]
        return None if account_id in self._inactive else email

    async def group_members(self, name: str, group_id: str | None = None) -> frozenset[str]:
        """Emails of a group's active members; cached for the sync."""
        if name in self._members:
            return self._members[name]
        params = {"groupId": group_id} if group_id else {"groupname": name}
        emails: set[str] = set()
        try:
            async for member in self._client.paginate_start_at(
                "/rest/api/3/group/member", {**params, "includeInactiveUsers": "false"}
            ):
                if isinstance(member, dict) and isinstance(member.get("accountId"), str):
                    self._emails.setdefault(member["accountId"], _email(member))
                    self._note_active(member)
                    email = _email(member)
                    if email is not None and _active(member):
                        emails.add(email)
        except HTTPStatusError as exc:
            if exc.status != 404:
                raise
            # A group that no longer exists has no members: that only narrows access.
        self._members[name] = frozenset(emails)
        self.expanded[name] = group_id
        return self._members[name]
