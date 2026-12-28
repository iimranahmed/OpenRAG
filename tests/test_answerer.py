"""Answerer flow with in-memory stores and a fake model (spec 003)."""

from pathlib import Path

from conftest import FakeLLM

from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.core.config import AccessConfig, GenerationConfig, SourceConfig
from openrag.core.models import Principal, SourceType
from openrag.embeddings import HashEmbedder
from openrag.generation.answerer import Answerer
from openrag.indexing import InMemoryKeywordStore, InMemoryVectorStore
from openrag.retrieval import HybridRetriever
from openrag.worker.pipeline import ingest

ANYONE = Principal(user_id="anyone")


async def answerer_for(
    sources: list[SourceConfig], llm: FakeLLM, gen: GenerationConfig | None = None
) -> Answerer:
    vec, kw = InMemoryVectorStore(HashEmbedder()), InMemoryKeywordStore()
    for src in sources:
        await ingest(build_connector(src), TextChunker(), [vec, kw])
    return Answerer(
        HybridRetriever([vec, kw]),
        llm,
        {s.name: s.type for s in sources},
        gen or GenerationConfig(),
    )


def files(name: str, path: Path, **access: object) -> SourceConfig:
    return SourceConfig(
        type=SourceType.FILES,
        name=name,
        options={"path": str(path)},
        access=AccessConfig(**(access or {"public": True})),  # type: ignore[arg-type]
    )


async def test_question_gets_a_cited_answer(docs_dir: Path) -> None:
    llm = FakeLLM("Gateway timeouts use exponential backoff [1].")
    a = await answerer_for([files("docs", docs_dir)], llm)
    answer = await a.answer("What is the retry policy for gateway timeouts?", ANYONE)
    assert answer.answer == "Gateway timeouts use exponential backoff [1]."
    [c] = answer.citations
    assert (c.id, c.document_id, c.title, c.source) == (
        1,
        "docs:payments.md",
        "payments.md",
        SourceType.FILES,
    )
    assert c.url and c.url.endswith("payments.md")
    assert answer.latency_ms >= 0
    system, prompt = llm.calls[0]
    assert "exponential backoff" in prompt and "NO_ANSWER" in system


async def test_two_cited_documents_get_their_own_numbers(docs_dir: Path) -> None:
    llm = FakeLLM("Retries back off [1]; read the handbook [2].")
    a = await answerer_for([files("docs", docs_dir)], llm)
    answer = await a.answer("retry policy and the handbook", ANYONE)
    assert [c.id for c in answer.citations] == [1, 2]
    assert len({c.document_id for c in answer.citations}) == 2


async def test_passage_limits_are_respected(tmp_path: Path) -> None:
    for i in range(12):
        (tmp_path / f"doc{i:02d}.md").write_text(
            f"# Doc {i}\n\nledger reconciliation note {i} " + "x" * 200
        )
    llm = FakeLLM("Notes [1].")
    a = await answerer_for([files("docs", tmp_path)], llm, GenerationConfig(max_passages=3))
    await a.answer("ledger reconciliation", ANYONE)
    assert llm.calls[0][1].count("<passage>") == 3

    llm2 = FakeLLM("Notes [1].")
    a2 = await answerer_for(
        [files("docs", tmp_path)], llm2, GenerationConfig(max_passages=12, max_context_chars=1000)
    )
    await a2.answer("ledger reconciliation", ANYONE)
    passages = llm2.calls[0][1].count("<passage>")
    assert 1 <= passages < 12  # stopped before exceeding the character budget
