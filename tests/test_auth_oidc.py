"""OIDC token verification and key caching (spec 017 US1, research R2-R3)."""

from __future__ import annotations

import asyncio
import statistics
import time
from typing import Any

import jwt
import pytest
from auth_helpers import AUDIENCE, ISSUER, JWKS_URL, FakeProvider, claims, ec_key, rsa_key, sign

from openrag.auth.errors import AuthError, ProviderUnavailable
from openrag.auth.oidc import OIDCVerifier
from openrag.core.config import OIDCConfig


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def verifier(provider: FakeProvider, clock: Clock | None = None, **cfg: Any) -> OIDCVerifier:
    config = OIDCConfig.model_validate({"issuer": ISSUER, "audience": AUDIENCE, **cfg})
    return OIDCVerifier(config, provider.client(), clock=clock or Clock())


async def reason(v: OIDCVerifier, token: str) -> str:
    with pytest.raises(AuthError) as exc:
        await v.verify(token)
    return exc.value.reason


# T012: what is accepted and what is refused


async def test_valid_rs256_and_es256_tokens_are_accepted() -> None:
    provider = FakeProvider()
    v = verifier(provider)
    for key in provider.keys:
        got = await v.verify(sign(key, claims(sub=key.kid)))
        assert got["sub"] == key.kid and got["email"] == "alice@acme.test"


async def test_ps256_is_accepted() -> None:
    key = rsa_key("ps-1", "PS256")
    assert (await verifier(FakeProvider(keys=[key])).verify(sign(key)))["iss"] == ISSUER


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"exp": int(time.time()) - 120}, "Token expired"),
        ({"nbf": int(time.time()) + 120}, "Token not yet valid"),
        ({"iss": "https://evil.example.test"}, "Wrong token issuer"),
        ({"aud": "someone-else"}, "Wrong token audience"),
        ({"exp": None}, "Malformed token"),
        ({"iss": None}, "Malformed token"),
        ({"aud": None}, "Malformed token"),
    ],
)
async def test_claim_refusals(overrides: dict[str, Any], expected: str) -> None:
    provider = FakeProvider()
    assert await reason(verifier(provider), provider.token(**overrides)) == expected


async def test_audience_list_containing_ours_is_accepted() -> None:
    provider = FakeProvider()
    await verifier(provider).verify(provider.token(aud=["other", AUDIENCE]))


async def test_invalid_signature() -> None:
    provider = FakeProvider()
    forged = sign(rsa_key(kid=provider.key.kid))  # same kid, different private key
    assert await reason(verifier(provider), forged) == "Invalid token signature"


async def test_tampered_payload_is_refused() -> None:
    provider = FakeProvider()
    header, _, sig = provider.token().split(".")
    other = provider.token(email="mallory@acme.test").split(".")[1]
    assert await reason(verifier(provider), f"{header}.{other}.{sig}") in {
        "Invalid token signature"
    }


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "x" * 50 + ".y.z", "a.b"])
async def test_malformed(token: str) -> None:
    assert await reason(verifier(FakeProvider()), token) == "Malformed token"


async def test_unknown_key() -> None:
    provider = FakeProvider()
    stranger = rsa_key("never-published")
    assert await reason(verifier(provider), sign(stranger)) == "Unknown signing key"


async def test_alg_none_is_refused() -> None:
    provider = FakeProvider()
    token = jwt.encode(claims(), None, "none", {"kid": provider.key.kid})
    assert await reason(verifier(provider), token) == "Invalid token signature"


async def test_hs256_signed_with_the_public_key_is_refused() -> None:
    """Algorithm confusion: the RSA public key used as an HMAC secret."""
    import hmac
    from base64 import urlsafe_b64encode
    from hashlib import sha256
    from json import dumps

    from cryptography.hazmat.primitives import serialization

    provider = FakeProvider()
    pem = provider.key.private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )

    def b64(data: bytes) -> str:
        return urlsafe_b64encode(data).rstrip(b"=").decode()

    head = b64(dumps({"alg": "HS256", "typ": "JWT", "kid": provider.key.kid}).encode())
    body = b64(dumps(claims()).encode())
    sig = b64(hmac.new(pem, f"{head}.{body}".encode(), sha256).digest())
    assert await reason(verifier(provider), f"{head}.{body}.{sig}") == "Invalid token signature"


async def test_algorithm_outside_the_configured_list_is_refused() -> None:
    provider = FakeProvider()
    v = verifier(provider, algorithms=["ES256"])
    assert await reason(v, provider.token()) == "Invalid token signature"  # RS256 key


async def test_alg_must_match_the_key_type() -> None:
    """An ES256 header on an RSA key's kid is refused, not tried."""
    provider = FakeProvider()
    rsa, ec = provider.keys
    token = sign(ec, claims(), kid=rsa.kid)
    assert await reason(verifier(provider), token) == "Invalid token signature"


async def test_leeway() -> None:
    provider = FakeProvider()
    late = provider.token(exp=int(time.time()) - 30)
    await verifier(provider, leeway_seconds=60).verify(late)
    assert await reason(verifier(provider, leeway_seconds=0), late) == "Token expired"


# T013: finding, caching and refreshing keys


async def test_discovery_checks_the_issuer() -> None:
    provider = FakeProvider(issuer="https://evil.example.test")
    with pytest.raises(ProviderUnavailable):
        await verifier(provider).verify(FakeProvider().token())
    assert provider.jwks_requests == 0


async def test_jwks_url_skips_discovery() -> None:
    provider = FakeProvider()
    await verifier(provider, jwks_url=JWKS_URL).verify(provider.token())
    assert (provider.discovery_requests, provider.jwks_requests) == (0, 1)


async def test_keys_are_fetched_lazily_and_cached() -> None:
    provider = FakeProvider()
    v = verifier(provider)
    assert provider.jwks_requests == 0
    for _ in range(5):
        await v.verify(provider.token())
    assert (provider.discovery_requests, provider.jwks_requests) == (1, 1)


async def test_unknown_kid_burst_refreshes_once() -> None:
    """FR-013: 100 concurrent forged tokens cause 1 fetch, not 100."""
    provider = FakeProvider()
    clock = Clock()
    v = verifier(provider, clock)
    await v.verify(provider.token())
    clock.now += 61  # past refresh_min_seconds since the first fetch
    forged = [sign(rsa_key(f"forged-{i}")) for i in range(100)]
    results = await asyncio.gather(*(v.verify(t) for t in forged), return_exceptions=True)
    assert all(isinstance(r, AuthError) and r.reason == "Unknown signing key" for r in results)
    assert provider.jwks_requests == 2  # first fetch + one refresh


async def test_concurrent_first_requests_share_one_fetch() -> None:
    provider = FakeProvider()
    v = verifier(provider)
    await asyncio.gather(*(v.verify(provider.token()) for _ in range(50)))
    assert provider.jwks_requests == 1


async def test_unknown_kid_within_refresh_min_does_not_fetch() -> None:
    provider = FakeProvider()
    clock = Clock()
    v = verifier(provider, clock)
    await v.verify(provider.token())
    clock.now += 30
    assert await reason(v, sign(rsa_key("x"))) == "Unknown signing key"
    assert provider.jwks_requests == 1


async def test_keys_expire_after_cache_seconds() -> None:
    provider = FakeProvider()
    clock = Clock()
    v = verifier(provider, clock, cache_seconds=600)
    await v.verify(provider.token())
    clock.now += 599
    await v.verify(provider.token())
    assert provider.jwks_requests == 1
    clock.now += 2
    await v.verify(provider.token())
    assert provider.jwks_requests == 2


async def test_rotated_keys_are_picked_up_without_a_restart() -> None:
    provider = FakeProvider()
    clock = Clock()
    v = verifier(provider, clock)
    await v.verify(provider.token())
    provider.keys = [rsa_key("rsa-2")]
    clock.now += 61
    await v.verify(provider.token())  # unknown kid → refresh → accepted


async def test_provider_down_is_unavailable_never_acceptance() -> None:
    provider = FakeProvider(down=True)
    with pytest.raises(ProviderUnavailable):
        await verifier(provider).verify(provider.token())


async def test_provider_down_after_cache_expiry() -> None:
    provider = FakeProvider()
    clock = Clock()
    v = verifier(provider, clock, cache_seconds=60)
    await v.verify(provider.token())
    provider.down = True
    clock.now += 61
    with pytest.raises(ProviderUnavailable):
        await v.verify(provider.token())
    fetches = provider.jwks_requests
    with pytest.raises(ProviderUnavailable):  # no retry storm while it is down
        await v.verify(provider.token())
    assert provider.jwks_requests == fetches


async def test_keys_not_for_signing_are_ignored() -> None:
    """Symmetric ('oct') and encryption keys in the JWKS are never used to verify."""
    provider = FakeProvider()
    original = provider.handler

    def with_extra_keys(request):  # type: ignore[no-untyped-def]
        response = original(request)
        if str(request.url) == JWKS_URL:
            import httpx

            data = response.json()
            data["keys"].append({"kty": "oct", "kid": "hmac", "k": "c2VjcmV0"})
            return httpx.Response(200, json=data)
        return response

    provider.handler = with_extra_keys  # type: ignore[method-assign]
    v = verifier(provider)
    await v.verify(provider.token())
    hs = jwt.encode(claims(), "s" * 40, "HS256", {"kid": "hmac"})
    assert await reason(v, hs) == "Invalid token signature"


# T036: timing (SC-005)


async def test_verification_with_cached_keys_is_fast() -> None:
    """SC-005: p95 under 5 ms over 1,000 verifications (run three times before merge)."""
    provider = FakeProvider(keys=[ec_key(), rsa_key()])
    v = verifier(provider)
    tokens = [provider.token(), sign(provider.keys[1])]
    await v.verify(tokens[0])
    timings = []
    for i in range(1000):
        start = time.perf_counter()
        await v.verify(tokens[i % 2])
        timings.append(time.perf_counter() - start)
    p95 = statistics.quantiles(timings, n=100)[94]
    assert p95 < 0.005, f"p95 {p95 * 1000:.2f} ms"
