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


# --- SourceConfig rules (US2, FR-004..FR-006; contracts/source-access-config.md)

from openrag.core.config import OpenRAGConfig, SourceConfig  # noqa: E402
from openrag.core.models import SourceType  # noqa: E402


@pytest.mark.parametrize("stype", ["files", "git"])
def test_files_and_git_sources_need_access(stype: str) -> None:
    with pytest.raises(ValidationError) as exc:
        SourceConfig(type=stype, name="private-notes", options={"path": "/tmp"})  # type: ignore[arg-type]
    msg = str(exc.value)
    assert "Source 'private-notes'" in msg and "has no access settings" in msg
    assert "public: true" in msg  # says how to fix it


@pytest.mark.parametrize("stype", ["files", "git"])
def test_access_that_grants_no_one_is_rejected(stype: str) -> None:
    with pytest.raises(ValidationError, match=r"Source 'repo' .*grants no one") as exc:
        SourceConfig(type=stype, name="repo", access=AccessConfig(public=False))  # type: ignore[arg-type]
    # Removing a source doesn't remove its indexed content (#6), so don't advise it.
    assert "remove it" not in str(exc.value)


def test_access_on_a_source_with_its_own_permissions_is_rejected() -> None:
    with pytest.raises(ValidationError, match=r"Source 'jira' \(jira\).*not supported"):
        SourceConfig(type=SourceType.JIRA, name="jira", access=AccessConfig(public=True))
    jira = SourceConfig(
        type=SourceType.JIRA,
        name="jira",
        options={"url": "https://acme.atlassian.net", "projects": ["PAY"]},
        auth={"type": "api_token", "email": "bot@acme.test", "secret_ref": "JIRA_TOKEN"},
    )
    assert jira.access is None
    assert SourceConfig(type=SourceType.CONFLUENCE, name="wiki").access is None


@pytest.mark.parametrize(
    "access",
    [
        {"users": "alice"},  # string instead of a list
        {"user": ["alice"]},  # unknown key
        {"public": "yes"},  # not a boolean
        {"groups": ["eng", " "]},  # empty name
    ],
)
def test_malformed_access_errors_name_the_source(access: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="Source 'billing'"):
        SourceConfig.model_validate(
            {"type": "files", "name": "billing", "options": {"path": "/tmp"}, "access": access}
        )


def test_every_bad_source_is_reported_at_once() -> None:
    with pytest.raises(ValidationError) as exc:
        OpenRAGConfig.model_validate(
            {
                "sources": [
                    {"type": "files", "name": "first-bad"},
                    {"type": "files", "name": "ok", "access": {"public": True}},
                    {"type": "git", "name": "second-bad", "access": {}},
                ]
            }
        )
    msg = str(exc.value)
    assert "first-bad" in msg and "second-bad" in msg and "'ok'" not in msg


def test_public_with_named_users_is_accepted() -> None:
    s = SourceConfig(
        type=SourceType.FILES,
        name="docs",
        access=AccessConfig(public=True, users={"alice"}),
    )
    assert s.access is not None and s.access.to_acl().public
