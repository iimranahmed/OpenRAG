from openrag.core.models import ACL, Chunk, Principal
from openrag.indexing import InMemoryKeywordStore


async def test_search_ranks_and_enforces_acl() -> None:
    store = InMemoryKeywordStore()
    await store.upsert(
        [
            Chunk(
                id="1",
                document_id="d1",
                content="retry with exponential backoff",
                position=0,
                acl=ACL(public=True),
            ),
            Chunk(
                id="2",
                document_id="d2",
                content="secret retry incident report",
                position=0,
                acl=ACL(groups={"sre"}),
            ),
            Chunk(id="3", document_id="d3", content="lunch menu", position=0, acl=ACL(public=True)),
        ]
    )
    anon = await store.search("retry", Principal(user_id="bob"), 10)
    assert [r.chunk.id for r in anon] == ["1"]

    sre = await store.search("retry incident", Principal(user_id="eve", groups={"sre"}), 10)
    assert [r.chunk.id for r in sre] == ["2", "1"]

    await store.delete_document("d1")
    assert len(store) == 2
