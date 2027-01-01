"""Token claims → Principal (spec 017 US2, research R4-R5, data-model.md)."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from auth_helpers import AUDIENCE, ISSUER

from openrag.auth.identity import map_groups, principal_from_claims
from openrag.core.config import AuthConfig

OIDC = {"issuer": ISSUER, "audience": AUDIENCE}


def auth(oidc: dict[str, Any] | None = None, **fields: Any) -> AuthConfig:
    return AuthConfig.model_validate(
        {"mode": "secured", "oidc": {**OIDC, **(oidc or {})}, **fields}
    )


def p(claims: dict[str, Any], a: AuthConfig | None = None) -> Any:
    return principal_from_claims({"sub": "u1", **claims}, a or auth())


@pytest.mark.parametrize(
    ("email", "expected"),
    [("Alice@Acme.test", "alice@acme.test"), ("  bob@acme.test ", "bob@acme.test")],
)
def test_user_name_is_lowercased_and_stripped(email: str, expected: str) -> None:
    assert p({"email": email, "email_verified": True}).user_id == expected


@pytest.mark.parametrize("verified", [None, False, "true", 1, "True"])
def test_unverified_email_gives_no_user_name(verified: Any) -> None:
    claims = {"email": "alice@acme.test"}
    if verified is not None:
        claims["email_verified"] = verified
    assert p(claims).user_id is None


@pytest.mark.parametrize("email", [None, "", "   ", 42, ["a@b"]])
def test_missing_or_odd_user_claim_gives_no_user_name(email: Any) -> None:
    claims: dict[str, Any] = {"email_verified": True}
    if email is not None:
        claims["email"] = email
    assert p(claims).user_id is None


def test_upn_without_a_verified_claim() -> None:
    a = auth({"user_claim": "upn", "verified_claim": None})
    assert p({"upn": "Alice@Acme.test"}, a).user_id == "alice@acme.test"
    assert p({"email": "alice@acme.test", "email_verified": True}, a).user_id is None


def test_custom_verified_claim() -> None:
    a = auth({"user_claim": "preferred_username", "verified_claim": "trusted"})
    assert p({"preferred_username": "Alice", "trusted": True}, a).user_id == "alice"
    assert p({"preferred_username": "Alice"}, a).user_id is None


@pytest.mark.parametrize(
    ("groups", "expected"),
    [
        (["payments", "eng"], {"payments", "eng"}),
        ("payments", {"payments"}),
        ([], set()),
        (None, set()),
        (42, set()),
        (["payments", 7], set()),
        ({"a": 1}, set()),
        (["payments", "", " "], {"payments"}),
    ],
)
def test_groups_claim_shapes(groups: Any, expected: set[str]) -> None:
    claims: dict[str, Any] = {}
    if groups is not None:
        claims["groups"] = groups
    assert p(claims).groups == expected


def test_custom_groups_claim() -> None:
    a = auth({"groups_claim": "roles"})
    assert p({"roles": ["x"], "groups": ["y"]}, a).groups == {"x"}


@pytest.mark.parametrize(
    "overage",
    [
        {"_claim_names": {"groups": "src1"}, "_claim_sources": {"src1": {}}},
        {"hasgroups": True},
    ],
)
def test_group_overage_gives_no_groups_and_is_logged(
    overage: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="openrag.auth")
    principal = p({"groups": ["payments"], **overage})
    assert principal.groups == set()
    [record] = [r for r in caplog.records if "overage" in r.getMessage()]
    assert "u1" in record.getMessage()


def test_group_map() -> None:
    gm = {"Payments Team": "payments", "Eng": ["eng", "builders"]}
    a = auth(group_map=gm)
    assert p({"groups": ["Payments Team", "Eng", "Other"]}, a).groups == {
        "payments",
        "eng",
        "builders",
        "Other",
    }
    assert map_groups({"Payments Team"}, a.group_map) == {"payments"}


def test_method_is_oidc_and_admin_from_group_after_mapping() -> None:
    a = auth(admin_group="openrag-admins", group_map={"IT Admins": "openrag-admins"})
    assert p({"groups": ["IT Admins"]}, a).admin is True
    assert p({"groups": ["openrag-admins"]}, a).admin is True
    assert p({"groups": ["eng"]}, a).admin is False
    assert p({"groups": ["openrag-admins"]}, auth()).admin is False
    assert p({}).method == "oidc"
