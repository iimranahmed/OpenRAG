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
