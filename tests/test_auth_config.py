"""The `auth` configuration section (spec 017, data-model.md, contracts/auth-config.md)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from openrag.core.config import AuthConfig, ClientCredential, OIDCConfig, OpenRAGConfig

OIDC = {"issuer": "https://login.example.test/realms/acme", "audience": "openrag"}
CLIENT = {"name": "support-bot", "secret_ref": "OPENRAG_CLIENT_SUPPORT_BOT"}


def auth(**fields: Any) -> AuthConfig:
    return AuthConfig.model_validate(fields)


def test_mode_is_required() -> None:
    with pytest.raises(ValidationError, match="mode"):
        auth()
    with pytest.raises(ValidationError, match="mode"):
        auth(mode="open")


def test_dev_mode_alone_is_valid() -> None:
    assert auth(mode="dev").mode == "dev"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("oidc", OIDC),
        ("clients", [CLIENT]),
        ("admin_group", "openrag-admins"),
        ("group_map", {"Payments Team": "payments"}),
    ],
)
def test_dev_mode_with_a_secured_field_is_refused(field: str, value: Any) -> None:
    with pytest.raises(ValidationError, match=f"auth.{field}"):
        auth(mode="dev", **{field: value})


def test_secured_needs_oidc_or_clients() -> None:
    with pytest.raises(ValidationError, match=r"auth.oidc.*auth.clients"):
        auth(mode="secured", admin_group="admins")
    assert auth(mode="secured", oidc=OIDC).oidc is not None
    assert auth(mode="secured", clients=[CLIENT]).clients[0].name == "support-bot"


def test_oidc_defaults() -> None:
    o = OIDCConfig.model_validate(OIDC)
    assert o.jwks_url is None
    assert o.user_claim == "email"
    assert o.verified_claim == "email_verified"
    assert o.groups_claim == "groups"
    assert o.algorithms == ["RS256", "PS256", "ES256"]
    assert (o.leeway_seconds, o.cache_seconds, o.refresh_min_seconds) == (60, 3600, 60)


@pytest.mark.parametrize(
    "url",
    [
        "https://login.example.test",
        "http://localhost:8080/realms/acme",
        "http://127.0.0.1:8080/realms/acme",
    ],
)
def test_issuer_https_or_localhost(url: str) -> None:
    assert OIDCConfig.model_validate({**OIDC, "issuer": url, "jwks_url": url}).issuer == url


@pytest.mark.parametrize("field", ["issuer", "jwks_url"])
@pytest.mark.parametrize(
    "url", ["http://login.example.test", "ftp://x", "login.example.test", "http://localhost.evil"]
)
def test_plain_http_urls_are_refused(field: str, url: str) -> None:
    with pytest.raises(ValidationError, match=field):
        OIDCConfig.model_validate({**OIDC, field: url})


def test_audience_is_required_and_not_empty() -> None:
    with pytest.raises(ValidationError, match="audience"):
        OIDCConfig.model_validate({"issuer": OIDC["issuer"]})
    with pytest.raises(ValidationError, match="audience"):
        OIDCConfig.model_validate({**OIDC, "audience": " "})


def test_verified_claim_null_only_with_a_non_email_user_claim() -> None:
    with pytest.raises(ValidationError, match="verified_claim"):
        OIDCConfig.model_validate({**OIDC, "verified_claim": None})
    o = OIDCConfig.model_validate({**OIDC, "user_claim": "upn", "verified_claim": None})
    assert o.verified_claim is None


@pytest.mark.parametrize("alg", ["none", "HS256", "HS512", "EdDSA", "RS1"])
def test_only_asymmetric_algorithms(alg: str) -> None:
    with pytest.raises(ValidationError, match="algorithms"):
        OIDCConfig.model_validate({**OIDC, "algorithms": ["RS256", alg]})


def test_algorithms_not_empty() -> None:
    with pytest.raises(ValidationError, match="algorithms"):
        OIDCConfig.model_validate({**OIDC, "algorithms": []})


@pytest.mark.parametrize(
    ("field", "bad", "good"),
    [
        ("leeway_seconds", [-1, 301], [0, 300]),
        ("cache_seconds", [59], [60, 86400]),
        ("refresh_min_seconds", [9], [10, 600]),
    ],
)
def test_timing_bounds(field: str, bad: list[int], good: list[int]) -> None:
    for v in bad:
        with pytest.raises(ValidationError, match=field):
            OIDCConfig.model_validate({**OIDC, field: v})
    for v in good:
        assert getattr(OIDCConfig.model_validate({**OIDC, field: v}), field) == v


@pytest.mark.parametrize("name", ["Support", "-bot", "bot!", "", "a b"])
def test_client_name_pattern(name: str) -> None:
    with pytest.raises(ValidationError, match="name"):
        ClientCredential.model_validate({**CLIENT, "name": name})


def test_client_defaults() -> None:
    c = ClientCredential.model_validate(CLIENT)
    assert c.groups == set() and c.admin is False


def test_client_secret_ref_required() -> None:
    with pytest.raises(ValidationError, match="secret_ref"):
        ClientCredential.model_validate({"name": "bot"})


def test_client_names_unique() -> None:
    with pytest.raises(ValidationError, match="support-bot"):
        auth(mode="secured", clients=[CLIENT, CLIENT])


def test_group_map_values() -> None:
    a = auth(mode="secured", oidc=OIDC, group_map={"A": "a", "B": ["b1", "b2"]})
    assert a.group_map == {"A": ["a"], "B": ["b1", "b2"]}
    for bad in ({"": "a"}, {"A": ""}, {"A": []}, {"A": ["a", " "]}):
        with pytest.raises(ValidationError, match="group_map"):
            auth(mode="secured", oidc=OIDC, group_map=bad)


def test_unknown_fields_are_refused() -> None:
    with pytest.raises(ValidationError, match="issuer_url"):
        auth(mode="secured", oidc={**OIDC, "issuer_url": "x"})


def test_openrag_config_auth_is_optional_in_the_model() -> None:
    assert OpenRAGConfig().auth is None
    assert OpenRAGConfig.model_validate({"auth": {"mode": "dev"}}).auth == auth(mode="dev")
