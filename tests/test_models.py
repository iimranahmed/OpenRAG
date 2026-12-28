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
