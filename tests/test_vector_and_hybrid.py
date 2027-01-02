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


# --- Spec 009 (#10): reranking after fusion ---------------------------------------------


class _FakeReranker:
    """Records what it was given and returns a chosen order."""

    def __init__(self, order: list[str] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.order = order

    async def rerank(self, query: str, chunks, top_k: int):  # type: ignore[no-untyped-def]
        self.calls.append([c.chunk.id for c in chunks])
        ordered = list(chunks)
        if self.order is not None:
            by_id = {c.chunk.id: c for c in chunks}
            ordered = [by_id[cid] for cid in self.order if cid in by_id]
        return ordered[:top_k]


async def test_reranker_reorders_the_fused_result_and_caps_at_rerank_top_k() -> None:
    stores = [InMemoryKeywordStore(), InMemoryVectorStore(HashEmbedder())]
    for s in stores:
        await s.upsert(CHUNKS)
    reranker = _FakeReranker(order=["2", "1"])
    retriever = HybridRetriever(stores, reranker=reranker, rerank_top_k=2)
    hits = await retriever.search("retry policy", Principal(user_id="eve", groups={"sre"}), 10)
    assert [h.chunk.id for h in hits] == ["2", "1"]
    assert reranker.calls and len(reranker.calls[0]) == 3  # all visible candidates


async def test_without_a_reranker_results_are_unchanged() -> None:
    stores = [InMemoryKeywordStore(), InMemoryVectorStore(HashEmbedder())]
    for s in stores:
        await s.upsert(CHUNKS)
    baseline = await HybridRetriever(stores).search(
        "retry policy", Principal(user_id="eve", groups={"sre"}), 2
    )
    no_rerank = await HybridRetriever(stores, reranker=None).search(
        "retry policy", Principal(user_id="eve", groups={"sre"}), 2
    )
    assert [h.chunk.id for h in no_rerank] == [h.chunk.id for h in baseline]


async def test_reranker_cap_is_the_smaller_of_top_k_and_candidates() -> None:
    stores = [InMemoryKeywordStore(), InMemoryVectorStore(HashEmbedder())]
    for s in stores:
        await s.upsert(CHUNKS)
    reranker = _FakeReranker()
    hits = await HybridRetriever(stores, reranker=reranker, rerank_top_k=8).search(
        "retry policy", Principal(user_id="eve", groups={"sre"}), 10
    )
    assert [h.chunk.id for h in hits] == ["1", "2", "3"]  # all candidates; no padding


async def test_empty_candidates_do_not_call_the_reranker() -> None:
    reranker = _FakeReranker()
    retriever = HybridRetriever([], reranker=reranker, rerank_top_k=5)
    assert await retriever.search("anything", Principal(user_id="bob"), 5) == []
    assert reranker.calls == []


async def test_outside_reranker_sees_only_visible_candidates(
    two_sources: tuple[Path, Path],
) -> None:
    """FR-004: the reranker only sees what the caller may see (Principle I)."""
    restricted, public = two_sources
    vec, kw = InMemoryVectorStore(HashEmbedder()), InMemoryKeywordStore()
    for src in (
        files_source("ledger", restricted, users=["alice"], groups=["payments"]),
        files_source("lunch", public, public=True),
    ):
        await ingest(build_connector(src), TextChunker(), [vec, kw])
    reranker = _FakeReranker()
    retriever = HybridRetriever([vec, kw], reranker=reranker, rerank_top_k=8)
    hits = await retriever.search("ledger reconciliation payments vault", OUTSIDER, 10)
    assert not any(RESTRICTED_TEXT in h.chunk.content for h in hits)
    seen = " ".join(reranker.calls[0])
    assert seen and seen.startswith("lunch:")  # document ids only from the public source
    assert all("ledger:" not in cid for cid in reranker.calls[0])


# --- Review of #39: the reranker sees the whole candidate pool, not just top_k ------------


async def test_reranker_can_promote_a_candidate_ranked_below_top_k() -> None:
    """With top_k=1 the reranker must still see the other candidates and be able to
    promote one of them (review of #39, item 1)."""
    stores = [InMemoryKeywordStore(), InMemoryVectorStore(HashEmbedder())]
    for s in stores:
        await s.upsert(CHUNKS)
    reranker = _FakeReranker(order=["3"])  # the candidate the fusion ranked last
    retriever = HybridRetriever(stores, reranker=reranker, rerank_top_k=1)
    hits = await retriever.search("retry policy", Principal(user_id="eve", groups={"sre"}), 1)
    assert [h.chunk.id for h in hits] == ["3"]
    assert len(reranker.calls[0]) == 3  # the whole visible pool was sent, not just 1


def test_reranker_config_requires_a_base_url() -> None:
    """OpenAI has no /rerank endpoint, so base_url has no default (review of #39, item 5)."""
    from pydantic import ValidationError

    from openrag.core.config import RerankerConfig

    with pytest.raises(ValidationError):
        RerankerConfig()  # type: ignore[call-arg]
    cfg = RerankerConfig(base_url="http://localhost:8080/v1")
    assert cfg.base_url == "http://localhost:8080/v1"


def test_reranker_config_rejects_an_unknown_provider() -> None:
    """An old `provider: local` config is a clear config error at load, not a startup
    traceback (review of #39, item 2)."""
    from pydantic import ValidationError

    from openrag.core.config import RerankerConfig

    with pytest.raises(ValidationError, match="Unknown reranker provider 'local'"):
        RerankerConfig(provider="local", base_url="http://localhost:8080/v1")
