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
    sources: list[SourceConfig],
    llm: FakeLLM,
    gen: GenerationConfig | None = None,
    context_chars: int | None = None,
) -> Answerer:
    vec, kw = InMemoryVectorStore(HashEmbedder()), InMemoryKeywordStore()
    for src in sources:
        await ingest(build_connector(src), TextChunker(), [vec, kw])
    return Answerer(
        HybridRetriever([vec, kw]),
        llm,
        {s.name: s.type for s in sources},
        gen or GenerationConfig(),
        context_chars=context_chars,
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


async def test_restricted_text_never_reaches_the_model(two_sources: tuple[Path, Path]) -> None:
    from conftest import PUBLIC_TEXT, RESTRICTED_TEXT

    restricted, public = two_sources
    sources = [files("ledger", restricted, groups=["payments"]), files("lunch", public)]
    question = "ledger reconciliation payments vault lunch menu"

    outsider_llm = FakeLLM("Here [1] and [2] and [3].")  # tries to cite everything
    a = await answerer_for(sources, outsider_llm)
    answer = await a.answer(question, Principal(user_id="bob", groups={"eng"}))
    system, prompt = outsider_llm.calls[0]
    assert RESTRICTED_TEXT not in prompt and RESTRICTED_TEXT not in system
    assert "ledger:" not in prompt and "ledger.md" not in prompt
    assert PUBLIC_TEXT in prompt
    assert all(not c.document_id.startswith("ledger:") for c in answer.citations)
    assert RESTRICTED_TEXT not in answer.answer

    member_llm = FakeLLM("Ledger [1].")
    b = await answerer_for(sources, member_llm)
    await b.answer(question, Principal(user_id="carol", groups={"payments"}))
    assert RESTRICTED_TEXT in member_llm.calls[0][1]


async def test_sources_filter_limits_the_prompt(two_sources: tuple[Path, Path]) -> None:
    from conftest import PUBLIC_TEXT, RESTRICTED_TEXT

    restricted, public = two_sources
    sources = [files("ledger", restricted), files("lunch", public)]
    llm = FakeLLM("Lunch [1].")
    a = await answerer_for(sources, llm)
    await a.answer("ledger reconciliation lunch menu", ANYONE, sources=["lunch"])
    prompt = llm.calls[0][1]
    assert PUBLIC_TEXT in prompt and RESTRICTED_TEXT not in prompt


async def test_no_passages_means_no_model_call(
    tmp_path: Path, two_sources: tuple[Path, Path]
) -> None:
    from openrag.generation.citations import NO_ANSWER_MESSAGE

    empty = tmp_path / "empty"
    empty.mkdir()
    llm = FakeLLM("should not be called [1]")
    a = await answerer_for([files("empty", empty)], llm)
    answer = await a.answer("anything at all", ANYONE)
    assert (answer.answer, answer.citations, llm.calls) == (NO_ANSWER_MESSAGE, [], [])

    restricted, _ = two_sources  # only content the caller can't see
    llm2 = FakeLLM("should not be called [1]")
    b = await answerer_for([files("ledger", restricted, groups=["payments"])], llm2)
    answer2 = await b.answer("ledger reconciliation", Principal(user_id="bob"))
    assert (answer2.answer, answer2.citations, llm2.calls) == (NO_ANSWER_MESSAGE, [], [])


async def test_small_source_is_not_crowded_out_by_a_big_one(tmp_path: Path) -> None:
    """Tushar's case: the source filter must apply in the store query, not after the top 50."""
    big, small = tmp_path / "big", tmp_path / "small"
    big.mkdir()
    small.mkdir()
    for i in range(80):
        (big / f"note{i:02d}.md").write_text(
            f"# Note {i}\n\nledger reconciliation quarterly report {i}"
        )
    (small / "answer.md").write_text("# Answer\n\nledger reconciliation is done by the vault team")
    llm = FakeLLM("The vault team [1].")
    a = await answerer_for([files("big", big), files("small", small)], llm)
    answer = await a.answer("ledger reconciliation quarterly report", ANYONE, sources=["small"])
    assert llm.calls, "the model should be asked: the small source has a matching passage"
    prompt = llm.calls[0][1]
    assert "vault team" in prompt and prompt.count("<passage>") == 1  # only the small source
    assert [c.document_id for c in answer.citations] == ["small:answer.md"]


# --- Spec 014 US2 (#32): passages sized to the model's context window


def test_default_budget_is_unchanged_and_a_small_window_shrinks_it() -> None:
    from openrag.core.config import PROMPT_ALLOWANCE_TOKENS, LLMConfig
    from openrag.generation.answerer import passage_char_budget

    assert passage_char_budget(GenerationConfig(), LLMConfig()) == 24_000
    small = LLMConfig(context_tokens=1024 + PROMPT_ALLOWANCE_TOKENS + 600, max_tokens=1024)
    assert passage_char_budget(GenerationConfig(), small) == 600 * 3


async def test_small_budget_sends_fewer_passages(tmp_path: Path) -> None:
    for i in range(12):
        (tmp_path / f"doc{i:02d}.md").write_text(
            f"# Doc {i}\n\nledger reconciliation note {i} " + "x" * 200
        )
    wide, narrow = FakeLLM("Notes [1]."), FakeLLM("Notes [1].")
    gen = GenerationConfig(max_passages=12)
    await (await answerer_for([files("docs", tmp_path)], wide, gen)).answer("ledger", ANYONE)
    a = await answerer_for([files("docs", tmp_path)], narrow, gen, context_chars=600)
    await a.answer("ledger", ANYONE)
    assert 1 <= narrow.calls[0][1].count("<passage>") < wide.calls[0][1].count("<passage>")


async def test_trimmed_prompt_still_holds_only_what_the_caller_may_see(
    two_sources: tuple[Path, Path],
) -> None:
    from conftest import PUBLIC_TEXT, RESTRICTED_TEXT

    restricted, public = two_sources
    sources = [files("ledger", restricted, groups=["payments"]), files("lunch", public)]
    llm = FakeLLM("Lunch [1].")
    a = await answerer_for(sources, llm, context_chars=1000)
    await a.answer("ledger reconciliation payments vault lunch menu", Principal(user_id="bob"))
    prompt = llm.calls[0][1]
    assert RESTRICTED_TEXT not in prompt and "ledger" not in prompt.split("Question:")[0]
    assert PUBLIC_TEXT in prompt
