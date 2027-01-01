"""Who is calling the API (spec 017, ADR 0014).

``build_authenticator(config)`` turns the ``auth`` section into an ``Authenticator``;
the API's ``caller`` dependency asks it for the ``Principal`` of every request.

- ``dev``: identity from the ``X-OpenRAG-User`` / ``X-OpenRAG-Groups`` headers, unverified;
  every caller is an administrator.
- ``secured``: ``Authorization: Bearer <token-or-client-secret>``; the headers are ignored.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import httpx
from dotenv import dotenv_values

from openrag.auth.clients import ClientAuthenticator
from openrag.auth.errors import AuthError, AuthNotConfigured, AuthSetupError, ProviderUnavailable
from openrag.auth.identity import principal_from_claims
from openrag.auth.oidc import OIDCVerifier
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


_JWT_SHAPE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*$")


class Authenticator:
    """Resolves each request's caller; built once per app."""

    def __init__(
        self,
        auth: AuthConfig,
        oidc: OIDCVerifier | None = None,
        http: httpx.AsyncClient | None = None,
        clients: ClientAuthenticator | None = None,
    ) -> None:
        self.mode = auth.mode
        self._auth = auth
        self._oidc = oidc
        self._clients = clients
        self._http = http

    async def authenticate(
        self, authorization: str | None, dev_user: str, dev_groups: str
    ) -> Principal:
        if self.mode == "dev":
            groups = {g.strip() for g in dev_groups.split(",") if g.strip()}
            return Principal(user_id=dev_user, groups=groups, admin=True, method="dev")
        credential = _bearer(authorization)
        if _JWT_SHAPE.match(credential):
            if self._oidc is None:
                raise AuthError("Malformed token")
            claims = await self._oidc.verify(credential)
            return principal_from_claims(claims, self._auth)
        if self._clients is None:
            raise AuthError("Unknown client credential")
        return self._clients.authenticate(credential)

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()


def _bearer(authorization: str | None) -> str:
    scheme, _, value = (authorization or "").strip().partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise AuthError("Missing credentials")
    return value.strip()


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
    clients = None
    if auth.clients:
        # Secrets resolve like ${VAR} in openrag.yaml: environment first, then ./.env.
        env = {**dotenv_values(Path.cwd() / ".env"), **os.environ}
        clients = ClientAuthenticator(auth.clients, env)
    if auth.oidc is None:
        return Authenticator(auth, clients=clients)
    # The authenticator owns its HTTP client, including one passed in (tests).
    http = http or httpx.AsyncClient(follow_redirects=False)
    return Authenticator(auth, OIDCVerifier(auth.oidc, http), http, clients)
