"""AccessConfig: who may see a source's content (spec 001, data-model.md AccessConfig)."""

import pytest
from pydantic import ValidationError

from openrag.core.config import AccessConfig
from openrag.core.models import ACL


def test_defaults_grant_no_one() -> None:
    a = AccessConfig()
    assert (a.public, a.users, a.groups) == (False, set(), set())
    assert not a.grants_anyone()


@pytest.mark.parametrize(
    "kwargs", [{"public": True}, {"users": ["alice"]}, {"groups": ["payments"]}]
)
def test_grants_anyone(kwargs: dict[str, object]) -> None:
    assert AccessConfig(**kwargs).grants_anyone()  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["yes", "true", 1, 0, None])
def test_public_accepts_only_real_booleans(value: object) -> None:
    with pytest.raises(ValidationError):
        AccessConfig(public=value)  # type: ignore[arg-type]


@pytest.mark.parametrize("field", ["users", "groups"])
def test_lists_reject_a_plain_string(field: str) -> None:
    with pytest.raises(ValidationError):
        AccessConfig(**{field: "alice"})  # type: ignore[arg-type]


@pytest.mark.parametrize("field", ["users", "groups"])
def test_names_are_trimmed_and_case_sensitive(field: str) -> None:
    a = AccessConfig(**{field: ["  alice ", "Alice"]})  # type: ignore[arg-type]
    assert getattr(a, field) == {"alice", "Alice"}


@pytest.mark.parametrize("field", ["users", "groups"])
@pytest.mark.parametrize("name", ["", "   "])
def test_empty_names_are_rejected(field: str, name: str) -> None:
    with pytest.raises(ValidationError):
        AccessConfig(**{field: ["alice", name]})  # type: ignore[arg-type]


def test_unknown_keys_are_rejected() -> None:
    with pytest.raises(ValidationError, match="user"):
        AccessConfig(user=["alice"])  # type: ignore[call-arg]


def test_to_acl_matches_the_settings() -> None:
    a = AccessConfig(public=False, users=["alice"], groups=["payments"])  # type: ignore[arg-type]
    assert a.to_acl() == ACL(public=False, users={"alice"}, groups={"payments"})


def test_fingerprint_is_stable_and_order_independent() -> None:
    a = AccessConfig(users=["alice", "bob"], groups=["x", "y"])  # type: ignore[arg-type]
    b = AccessConfig(users=["bob", "alice"], groups=["y", "x"])  # type: ignore[arg-type]
    assert a.fingerprint() == b.fingerprint()
    assert len(a.fingerprint()) == 12
    assert all(c in "0123456789abcdef" for c in a.fingerprint())


@pytest.mark.parametrize(
    "other",
    [
        {"users": ["alice", "bob"], "groups": ["x", "y"], "public": True},
        {"users": ["alice"], "groups": ["x", "y"]},
        {"users": ["alice", "bob"], "groups": ["x"]},
        # moving a name between lists must change it too
        {"users": ["alice", "bob", "x"], "groups": ["y"]},
    ],
)
def test_fingerprint_changes_with_any_field(other: dict[str, object]) -> None:
    base = AccessConfig(users=["alice", "bob"], groups=["x", "y"])  # type: ignore[arg-type]
    assert AccessConfig(**other).fingerprint() != base.fingerprint()  # type: ignore[arg-type]
