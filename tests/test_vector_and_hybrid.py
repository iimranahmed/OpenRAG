from pathlib import Path

import pytest
from conftest import PUBLIC_TEXT, RESTRICTED_TEXT

from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.core.config import AccessConfig, OpenRAGConfig, SourceConfig, StoreConfig
from openrag.core.models import ACL, Chunk, Principal, SourceType
from openrag.embeddings import HashEmbedder
from openrag.indexing import InMemoryKeywordStore, InMemoryVectorStore
from openrag.indexing.factory import build_index
from openrag.retrieval import HybridRetriever
from openrag.worker.pipeline import ingest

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


def files_source(name: str, path: Path, **access: object) -> SourceConfig:
    return SourceConfig(
        type=SourceType.FILES,
        name=name,
        options={"path": str(path)},
        access=AccessConfig(**access),  # type: ignore[arg-type]
    )


MEMBER = Principal(user_id="carol", groups={"payments"})
NAMED = Principal(user_id="alice")  # listed by name, not in the group
OUTSIDER = Principal(user_id="bob", groups={"eng"})
ANONYMOUS = Principal(user_id="anonymous")  # what the API uses without identity headers


@pytest.mark.parametrize("mode", ["vector", "keyword", "hybrid"])
async def test_restricted_source_is_hidden_from_outsiders_in_memory(
    two_sources: tuple[Path, Path], mode: str
) -> None:
    restricted, public = two_sources
    vec, kw = InMemoryVectorStore(HashEmbedder()), InMemoryKeywordStore()
    for src in (
        files_source("ledger", restricted, users=["alice"], groups=["payments"]),
        files_source("lunch", public, public=True),
    ):
        await ingest(build_connector(src), TextChunker(), [vec, kw])
    searcher = {"vector": vec, "keyword": kw, "hybrid": HybridRetriever([vec, kw])}[mode]

    async def found(p: Principal, query: str) -> list[str]:
        return [h.chunk.content for h in await searcher.search(query, p, 10)]

    for allowed in (MEMBER, NAMED):
        assert any(RESTRICTED_TEXT in c for c in await found(allowed, "ledger reconciliation"))
    for denied in (OUTSIDER, ANONYMOUS):
        hits = await found(denied, "ledger reconciliation payments vault")
        assert not any(RESTRICTED_TEXT in c for c in hits)
        assert any(PUBLIC_TEXT in c for c in await found(denied, "lunch menu"))


# --- Spec 013: document_chunks (store level, ACL + order) ---------------------------------


async def test_document_chunks_filters_by_acl_and_orders_by_position() -> None:
    from openrag.indexing import InMemoryKeywordStore, InMemoryVectorStore

    chunks = [
        Chunk(id="d#2", document_id="docs:d", position=2, content="third", acl=ACL(public=True)),
        Chunk(id="d#0", document_id="docs:d", position=0, content="first", acl=ACL(public=True)),
        Chunk(id="d#1", document_id="docs:d", position=1, content="second", acl=ACL(public=True)),
        Chunk(
            id="s#0",
            document_id="docs:secret",
            position=0,
            content="secret",
            acl=ACL(groups={"payments"}),
        ),
    ]
    for store in (InMemoryKeywordStore(), InMemoryVectorStore(HashEmbedder())):
        await store.upsert(chunks)
        got = await store.document_chunks("docs:d", Principal(user_id="bob"))
        assert [c.id for c in got] == ["d#0", "d#1", "d#2"]
        assert await store.document_chunks("docs:secret", Principal(user_id="bob")) == []
        assert len(await store.document_chunks("docs:secret", MEMBER)) == 1
        assert await store.document_chunks("docs:missing", Principal(user_id="bob")) == []
