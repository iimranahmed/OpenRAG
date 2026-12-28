import pytest

from openrag.core.config import OpenRAGConfig, StoreConfig
from openrag.core.models import ACL, Chunk, Principal
from openrag.embeddings import HashEmbedder
from openrag.indexing import InMemoryKeywordStore, InMemoryVectorStore
from openrag.indexing.factory import build_index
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
    index = build_index(OpenRAGConfig())
    assert [type(s) for s in index.writers] == [InMemoryVectorStore, InMemoryKeywordStore]
    assert index.searchers == index.writers


def test_factory_postgres_keyword_shares_the_pgvector_table() -> None:
    from openrag.indexing.pgvector import PgKeywordSearcher, PgVectorStore

    index = build_index(
        OpenRAGConfig(
            vector_store=StoreConfig(type="pgvector", url="postgresql://unused"),
            keyword_store=StoreConfig(type="postgres", text_search_config="simple"),
        )
    )
    [store] = index.writers  # written once...
    assert isinstance(store, PgVectorStore)
    assert store.text_search_config == "simple"
    assert index.searchers[0] is store  # ...searched twice
    assert isinstance(index.searchers[1], PgKeywordSearcher)
    assert index.searchers[1].store is store


def test_factory_skips_fulltext_checks_when_keyword_search_is_not_postgres() -> None:
    from openrag.indexing.pgvector import PgVectorStore

    index = build_index(
        OpenRAGConfig(
            vector_store=StoreConfig(type="pgvector", url="postgresql://unused"),
            keyword_store=StoreConfig(type="memory", text_search_config="simple"),
        )
    )
    [pg] = [w for w in index.writers if isinstance(w, PgVectorStore)]
    assert pg.keyword_search is False
    assert pg.text_search_config == "simple"  # new tables still get the configured language


def test_factory_rejects_bad_combinations() -> None:
    with pytest.raises(NotImplementedError):
        build_index(OpenRAGConfig(keyword_store=StoreConfig(type="opensearch")))
    with pytest.raises(ValueError, match="url"):
        build_index(OpenRAGConfig(vector_store=StoreConfig(type="pgvector")))
    with pytest.raises(ValueError, match="pgvector"):
        build_index(OpenRAGConfig(keyword_store=StoreConfig(type="postgres")))
