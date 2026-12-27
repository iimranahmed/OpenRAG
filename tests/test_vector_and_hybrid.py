import pytest

from openrag.core.config import OpenRAGConfig, StoreConfig
from openrag.core.models import ACL, Chunk, Principal
from openrag.embeddings import HashEmbedder
from openrag.indexing import InMemoryKeywordStore, InMemoryVectorStore
from openrag.indexing.factory import build_stores
from openrag.retrieval import HybridRetriever

CHUNKS = [
    Chunk(
        id="1",
        document_id="d1",
        content="exponential backoff retry policy",
        position=0,
        acl=ACL(public=True),
    ),
    Chunk(
        id="2",
        document_id="d2",
        content="retry policy incident review",
        position=0,
        acl=ACL(groups={"sre"}),
    ),
    Chunk(id="3", document_id="d3", content="team lunch menu", position=0, acl=ACL(public=True)),
]


async def test_vector_store_ranks_and_filters_by_acl() -> None:
    store = InMemoryVectorStore(HashEmbedder())
    await store.upsert(CHUNKS)
    anon = await store.search("retry policy", Principal(user_id="bob"), 10)
    assert [r.chunk.id for r in anon][0] == "1"
    assert "2" not in {r.chunk.id for r in anon}
    assert anon[0].chunk.embedding is None  # vectors are not returned to callers

    await store.delete_document("d1")
    assert len(store) == 2


async def test_hybrid_fuses_stores() -> None:
    stores = [InMemoryKeywordStore(), InMemoryVectorStore(HashEmbedder())]
    for s in stores:
        await s.upsert(CHUNKS)
    hits = await HybridRetriever(stores).search(
        "retry policy", Principal(user_id="eve", groups={"sre"}), 2
    )
    assert {h.chunk.id for h in hits} == {"1", "2"}
    assert all(h.retriever == "rrf" for h in hits)


def test_factory_defaults_to_memory_stores() -> None:
    stores = build_stores(OpenRAGConfig())
    assert [type(s) for s in stores] == [InMemoryKeywordStore, InMemoryVectorStore]


def test_factory_rejects_unimplemented_and_missing_url() -> None:
    with pytest.raises(NotImplementedError):
        build_stores(OpenRAGConfig(keyword_store=StoreConfig(type="opensearch")))
    with pytest.raises(ValueError, match="url"):
        build_stores(OpenRAGConfig(vector_store=StoreConfig(type="pgvector")))
