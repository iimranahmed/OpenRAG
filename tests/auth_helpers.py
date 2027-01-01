"""Test identity provider: generated keys, signed tokens, discovery and JWKS over
httpx.MockTransport (spec 017, research R11). No network, no real provider."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm, RSAAlgorithm

ISSUER = "https://login.example.test/realms/acme"
AUDIENCE = "openrag"
JWKS_URL = f"{ISSUER}/protocol/openid-connect/certs"
DISCOVERY_URL = f"{ISSUER}/.well-known/openid-configuration"


@dataclass
class SigningKey:
    kid: str
    alg: str
    private: Any

    def jwk(self) -> dict[str, Any]:
        public = self.private.public_key()
        algo = RSAAlgorithm if self.alg[0] in "RP" else ECAlgorithm
        data: dict[str, Any] = json.loads(algo.to_jwk(public))
        data.update(kid=self.kid, alg=self.alg, use="sig")
        return data


def rsa_key(kid: str = "rsa-1", alg: str = "RS256") -> SigningKey:
    return SigningKey(kid, alg, rsa.generate_private_key(public_exponent=65537, key_size=2048))


def ec_key(kid: str = "ec-1") -> SigningKey:
    return SigningKey(kid, "ES256", ec.generate_private_key(ec.SECP256R1()))


def claims(**overrides: Any) -> dict[str, Any]:
    """Valid claims for a verified user; pass a value of None to drop a claim."""
    now = int(time.time())
    base: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "user-123",
        "exp": now + 300,
        "iat": now,
        "email": "alice@acme.test",
        "email_verified": True,
        "groups": [],
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def sign(key: SigningKey, payload: dict[str, Any] | None = None, **headers: Any) -> str:
    hdr = {"kid": key.kid, **headers}
    alg = hdr.pop("alg", key.alg)
    return jwt.encode(payload if payload is not None else claims(), key.private, alg, hdr)


@dataclass
class FakeProvider:
    """Serves discovery and JWKS; counts requests; can rotate keys or go down."""

    keys: list[SigningKey] = field(default_factory=lambda: [rsa_key(), ec_key()])
    issuer: str = ISSUER
    down: bool = False
    discovery_requests: int = 0
    jwks_requests: int = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            return httpx.Response(503)
        url = str(request.url)
        if url == DISCOVERY_URL:
            self.discovery_requests += 1
            return httpx.Response(200, json={"issuer": self.issuer, "jwks_uri": JWKS_URL})
        if url == JWKS_URL:
            self.jwks_requests += 1
            return httpx.Response(200, json={"keys": [k.jwk() for k in self.keys]})
        return httpx.Response(404)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    @property
    def key(self) -> SigningKey:
        return self.keys[0]

    def token(self, **overrides: Any) -> str:
        return sign(self.key, claims(**overrides))
