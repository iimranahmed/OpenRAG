from openrag.core.models import Chunk, ScoredChunk
from openrag.retrieval import reciprocal_rank_fusion


def sc(cid: str) -> ScoredChunk:
    return ScoredChunk(
        chunk=Chunk(id=cid, document_id="d", content=cid, position=0), score=1, retriever="x"
    )


def test_rrf_rewards_agreement_across_lists() -> None:
    dense = [sc("a"), sc("b"), sc("c")]
    sparse = [sc("b"), sc("d"), sc("a")]
    fused = reciprocal_rank_fusion([dense, sparse])
    assert [r.chunk.id for r in fused[:2]] == ["b", "a"]
    assert {r.chunk.id for r in fused} == {"a", "b", "c", "d"}
    assert len(reciprocal_rank_fusion([dense, sparse], top_k=2)) == 2
