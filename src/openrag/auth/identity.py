"""Token claims to a Principal (spec 017, research R4-R5, data-model.md Principal).

The user name and groups must match the terms sources put in their ACLs: lower-cased
emails (Jira, spec 016) and configured group names. Anything doubtful gives *less*
access, never more: an unverified email is no user name, and an odd or overflowing
groups claim is no groups.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any

from openrag.core.config import AuthConfig, OIDCConfig
from openrag.core.models import Principal

log = logging.getLogger("openrag.auth")


def principal_from_claims(claims: Mapping[str, Any], auth: AuthConfig) -> Principal:
    """The caller behind verified token claims (``auth.oidc`` must be set)."""
    assert auth.oidc is not None
    groups = map_groups(_groups(claims, auth.oidc), auth.group_map)
    return Principal(
        user_id=_user_name(claims, auth.oidc),
        groups=groups,
        admin=auth.admin_group is not None and auth.admin_group in groups,
        method="oidc",
    )


def map_groups(groups: Iterable[str], group_map: Mapping[str, list[str]]) -> set[str]:
    """Rename groups per ``auth.group_map``; a name may map to several, others pass through."""
    mapped: set[str] = set()
    for name in groups:
        mapped.update(group_map.get(name, [name]))
    return mapped


def _user_name(claims: Mapping[str, Any], oidc: OIDCConfig) -> str | None:
    if oidc.verified_claim is not None and claims.get(oidc.verified_claim) is not True:
        return None  # exactly true: "true", 1 and missing all mean unverified (R4)
    value = claims.get(oidc.user_claim)
    if not isinstance(value, str):
        return None
    return value.strip().lower() or None


def _groups(claims: Mapping[str, Any], oidc: OIDCConfig) -> set[str]:
    name = oidc.groups_claim
    claim_names = claims.get("_claim_names")
    if claims.get("hasgroups") is True or (
        isinstance(claim_names, Mapping) and name in claim_names
    ):
        # Entra ID sends a pointer instead of the list when a user has too many groups.
        log.warning(
            "Groups claim overage for sub=%r: the token lists no groups, so the caller "
            "gets none (ask the provider to send only the groups OpenRAG needs)",
            str(claims.get("sub"))[:200],
        )
        return set()
    value = claims.get(name)
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(g, str) for g in value):
        return set()
    return {g.strip() for g in value if g.strip()}
