from openrag.core.models import ACL, Document, Principal, SourceType


def test_acl_allows_by_user_group_or_public() -> None:
    alice = Principal(user_id="alice", groups={"eng"})
    assert ACL(public=True).allows(alice)
    assert ACL(users={"alice"}).allows(alice)
    assert ACL(groups={"eng", "ops"}).allows(alice)
    assert not ACL(groups={"finance"}).allows(alice)
    assert not ACL().allows(alice)


def test_content_hash_changes_with_content() -> None:
    def doc(content: str) -> Document:
        return Document(
            id="d", source=SourceType.FILES, source_name="s", title="t", content=content
        )

    assert doc("a").content_hash == doc("a").content_hash
    assert doc("a").content_hash != doc("b").content_hash


def test_skipped_file_requires_a_path_and_a_known_reason() -> None:
    import pytest
    from pydantic import ValidationError

    from openrag.core.models import SkippedFile

    assert SkippedFile(path="logo.png", reason="binary").reason == "binary"
    assert SkippedFile(path="key.pem", reason="unreadable").path == "key.pem"
    with pytest.raises(ValidationError):
        SkippedFile(path="x", reason="too-big")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        SkippedFile(reason="binary")  # type: ignore[call-arg]


def test_no_user_name_matches_only_public_and_group_entries() -> None:
    """Spec 017 data-model.md Principal.user_id = None: matches no user ACL entry."""
    nobody = Principal(user_id=None, groups={"eng"})
    assert ACL(public=True).allows(nobody)
    assert ACL(groups={"eng"}).allows(nobody)
    assert not ACL(users={"alice"}).allows(nobody)
    assert not ACL(users={""}).allows(nobody)
    assert not ACL(users={"None"}).allows(nobody)
    assert not ACL().allows(Principal(user_id=None))


def test_principal_admin_and_method_defaults() -> None:
    p = Principal(user_id="alice")
    assert p.admin is False and p.method == "dev"
    assert Principal(user_id=None, admin=True, method="oidc").method == "oidc"
