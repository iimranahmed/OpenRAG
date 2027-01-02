"""Authentication errors and how they map to HTTP responses (spec 017, contracts/auth-api.md).

Nothing here ever carries a token or secret: only a fixed reason.
"""

from __future__ import annotations

from typing import Literal

Reason = Literal[
    "Missing credentials",
    "Malformed token",
    "Invalid token signature",
    "Token expired",
    "Token not yet valid",
    "Wrong token issuer",
    "Wrong token audience",
    "Unknown signing key",
    "Unknown client credential",
]

ADMIN_REQUIRED = "Administrator access required"
PROVIDER_UNAVAILABLE = "Identity provider unavailable; try again shortly"
RETRY_AFTER_SECONDS = 30

NOT_CONFIGURED = (
    "Set auth.mode: dev for local use (identities are NOT verified), or auth.mode: secured "
    "with auth.oidc and/or auth.clients. See README › Authentication."
)


class AuthNotConfigured(Exception):
    """The configuration has no ``auth`` section: the API refuses to start (research R7)."""

    def __init__(self) -> None:
        super().__init__(NOT_CONFIGURED)


class AuthSetupError(ValueError):
    """An ``auth`` setting can't be used at startup; names the field, never a value."""


class AuthError(Exception):
    """The caller's credentials are missing or unusable: 401."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason

    def www_authenticate(self) -> str:
        """RFC 6750 challenge; ``error`` is left out when no credentials were sent."""
        if self.reason == "Missing credentials":
            return 'Bearer realm="openrag"'
        return f'Bearer realm="openrag", error="invalid_token", error_description="{self.reason}"'


class ProviderUnavailable(Exception):
    """The provider's signing keys can't be fetched: 503; a token is never accepted unverified."""

    def __init__(self) -> None:
        super().__init__(PROVIDER_UNAVAILABLE)
