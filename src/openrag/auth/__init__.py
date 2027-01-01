"""Who is calling the API (spec 017, ADR 0014).

``build_authenticator(config)`` turns the ``auth`` section into an ``Authenticator``;
the API's ``caller`` dependency asks it for the ``Principal`` of every request.

- ``dev``: identity from the ``X-OpenRAG-User`` / ``X-OpenRAG-Groups`` headers, unverified;
  every caller is an administrator.
- ``secured``: ``Authorization: Bearer <token-or-client-secret>``; the headers are ignored.
"""

from __future__ import annotations

import logging

import httpx

from openrag.auth.errors import AuthError, AuthNotConfigured, AuthSetupError, ProviderUnavailable
from openrag.core.config import AuthConfig, OpenRAGConfig
from openrag.core.models import Principal

__all__ = [
    "AuthError",
    "AuthNotConfigured",
    "AuthSetupError",
    "Authenticator",
    "ProviderUnavailable",
    "build_authenticator",
    "require_auth",
]

log = logging.getLogger("openrag.auth")


def require_auth(config: OpenRAGConfig) -> AuthConfig:
    """The ``auth`` section, or ``AuthNotConfigured``: there is no silent default (R7)."""
    if config.auth is None:
        raise AuthNotConfigured()
    return config.auth


class Authenticator:
    """Resolves each request's caller; built once per app."""

    def __init__(self, auth: AuthConfig) -> None:
        self.mode = auth.mode

    async def authenticate(
        self, authorization: str | None, dev_user: str, dev_groups: str
    ) -> Principal:
        if self.mode == "dev":
            groups = {g.strip() for g in dev_groups.split(",") if g.strip()}
            return Principal(user_id=dev_user, groups=groups, admin=True, method="dev")
        raise AuthError("Missing credentials")

    async def aclose(self) -> None:
        return None


def build_authenticator(
    config: OpenRAGConfig, http: httpx.AsyncClient | None = None
) -> Authenticator:
    """Check the ``auth`` settings and build the authenticator, without contacting anyone."""
    auth = require_auth(config)
    if auth.mode == "dev":
        log.warning(
            "auth.mode is dev: caller identities come from X-OpenRAG-* headers and are NOT "
            "verified. Never expose this server to other people."
        )
    return Authenticator(auth)
