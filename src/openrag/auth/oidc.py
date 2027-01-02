"""OpenID Connect token verification (spec 017, research R2-R3).

Keys are found through discovery (or ``jwks_url``), fetched lazily with the app's async
httpx client, cached by ``kid`` for ``cache_seconds``, and refreshed on an unknown ``kid``
at most once per ``refresh_min_seconds``. One lock makes concurrent requests share a
fetch, so forged tokens can't flood the provider (FR-013). If keys can't be fetched the
caller gets ``ProviderUnavailable`` (503); a token is never accepted unverified.

PyJWT checks the signature with an explicit key and a one-algorithm allow-list, then the
claims. Tokens and secrets are never logged: only the reason, ``iss``, ``kid`` and ``sub``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt

from openrag.auth.errors import AuthError, ProviderUnavailable, Reason
from openrag.core.config import OIDCConfig, check_provider_url

log = logging.getLogger("openrag.auth")

# The key type each algorithm family needs; anything else is refused before verifying.
_KEY_TYPE = {"RS": "RSA", "PS": "RSA", "ES": "EC"}

_CLAIM_ERRORS: list[tuple[type[jwt.PyJWTError], Reason]] = [
    (jwt.ExpiredSignatureError, "Token expired"),
    (jwt.ImmatureSignatureError, "Token not yet valid"),
    (jwt.InvalidIssuerError, "Wrong token issuer"),
    (jwt.InvalidAudienceError, "Wrong token audience"),
    (jwt.InvalidSignatureError, "Invalid token signature"),
    (jwt.InvalidAlgorithmError, "Invalid token signature"),
]


class OIDCVerifier:
    """Verifies provider tokens; holds the in-memory key set (data-model.md KeySet)."""

    def __init__(
        self,
        config: OIDCConfig,
        http: httpx.AsyncClient,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.config = config
        self._http = http
        self._clock = clock
        self._lock = asyncio.Lock()
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at: float | None = None
        self._last_attempt: float | None = None
        self._jwks_url = config.jwks_url

    async def verify(self, token: str) -> dict[str, Any]:
        """The token's claims, or ``AuthError`` / ``ProviderUnavailable``."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise self._refuse("Malformed token", {}) from None
        alg, kid = header.get("alg"), header.get("kid")
        if not isinstance(alg, str) or alg not in self.config.algorithms:
            raise self._refuse("Invalid token signature", header)
        if kid is not None and not isinstance(kid, str):
            raise self._refuse("Malformed token", header)
        key = await self._signing_key(kid, header)
        if key.key_type != _KEY_TYPE[alg[:2]]:
            raise self._refuse("Invalid token signature", header)
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key.key,
                algorithms=[alg],
                audience=self.config.audience,
                issuer=self.config.issuer,
                leeway=self.config.leeway_seconds,
                options={"require": ["exp", "iss", "aud"]},
            )
        except jwt.PyJWTError as exc:
            reason: Reason = next(
                (r for kind, r in _CLAIM_ERRORS if isinstance(exc, kind)), "Malformed token"
            )
            raise self._refuse(reason, header, _unverified_claims(token)) from None
        return claims

    def _refuse(
        self, reason: Reason, header: dict[str, Any], claims: dict[str, Any] | None = None
    ) -> AuthError:
        claims = claims or {}
        log.warning(
            "Token refused: %s (iss=%r kid=%r sub=%r)",
            reason,
            _short(claims.get("iss")),
            _short(header.get("kid")),
            _short(claims.get("sub")),
        )
        return AuthError(reason)

    def _usable(self) -> bool:
        return (
            self._fetched_at is not None
            and self._clock() - self._fetched_at < self.config.cache_seconds
        )

    def _lookup(self, kid: str | None) -> jwt.PyJWK | None:
        if kid is not None:
            return self._keys.get(kid)
        # No kid: usable only when the provider publishes exactly one key.
        return next(iter(self._keys.values())) if len(self._keys) == 1 else None

    async def _signing_key(self, kid: str | None, header: dict[str, Any]) -> jwt.PyJWK:
        if self._usable() and (key := self._lookup(kid)) is not None:
            return key
        async with self._lock:  # concurrent callers share one fetch
            if self._usable() and (key := self._lookup(kid)) is not None:
                return key
            now = self._clock()
            recently = (
                self._last_attempt is not None
                and now - self._last_attempt < self.config.refresh_min_seconds
            )
            if not recently:
                self._last_attempt = now
                await self._fetch()
            if not self._usable():
                raise ProviderUnavailable()
            if (key := self._lookup(kid)) is None:
                raise self._refuse("Unknown signing key", header)
            return key

    async def _fetch(self) -> None:
        """Replace the key set; on any failure keep the old one and log why."""
        try:
            if self._jwks_url is None:
                self._jwks_url = await self._discover()
            response = await self._http.get(self._jwks_url, timeout=5.0)
            response.raise_for_status()
            published = response.json().get("keys")
            if not isinstance(published, list):
                raise ValueError("JWKS has no 'keys' list")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            log.error("Can't fetch the identity provider's signing keys: %s", exc)
            return
        keys: dict[str, jwt.PyJWK] = {}
        for jwk in published:
            if not isinstance(jwk, dict) or jwk.get("kty") not in ("RSA", "EC"):
                continue  # symmetric keys can never verify a token here
            if jwk.get("use", "sig") != "sig":
                continue
            try:
                key = jwt.PyJWK(jwk)
            except jwt.PyJWTError:
                continue
            keys[str(jwk.get("kid", ""))] = key
        self._keys = keys
        self._fetched_at = self._clock()
        log.info("Fetched %d signing keys from the identity provider", len(keys))

    async def _discover(self) -> str:
        url = self.config.issuer.rstrip("/") + "/.well-known/openid-configuration"
        response = await self._http.get(url, timeout=5.0)
        response.raise_for_status()
        document = response.json()
        if document.get("issuer") != self.config.issuer:
            raise ValueError(
                f"discovery document issuer {document.get('issuer')!r} is not "
                f"auth.oidc.issuer {self.config.issuer!r}"
            )
        jwks_uri = document.get("jwks_uri")
        if not isinstance(jwks_uri, str):
            raise ValueError("discovery document has no jwks_uri")
        return check_provider_url(jwks_uri)


def _unverified_claims(token: str) -> dict[str, Any]:
    """Claims for the log line only (never trusted)."""
    try:
        claims: dict[str, Any] = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError:
        return {}
    return claims


def _short(value: Any) -> str | None:
    return None if value is None else str(value)[:200]
