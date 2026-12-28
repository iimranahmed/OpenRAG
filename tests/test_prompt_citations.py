"""Prompt building and citation post-processing (spec 003, research R4)."""

from openrag.core.models import ACL, Chunk, ScoredChunk, SourceType
from openrag.generation.citations import finalize
from openrag.generation.prompt import SYSTEM_PROMPT, build_user_message, group_passages


def hit(doc: str, text: str, n: int = 0, **meta: object) -> ScoredChunk:
    md = {"title": doc.split(":", 1)[1], "source": "files", "source_name": doc.split(":")[0]}
    md.update(meta)  # type: ignore[arg-type]
    chunk = Chunk(
        id=f"{doc}#{n}",
        document_id=doc,
        content=text,
        position=n,
        metadata=md,
        acl=ACL(public=True),
    )
    return ScoredChunk(chunk=chunk, score=1.0, retriever="test")


HITS = [
    hit("docs:a.md", "alpha one", 0, url="file:///a.md"),
    hit("docs:b.md", "beta one", 0),
    hit("docs:a.md", "alpha two", 1, url="file:///a.md"),
]


def test_passages_are_grouped_by_document_in_ranking_order() -> None:
    docs = group_passages(HITS, {})
    assert [(d.number, d.document_id, d.passages) for d in docs] == [
        (1, "docs:a.md", ["alpha one", "alpha two"]),
        (2, "docs:b.md", ["beta one"]),
    ]
    assert docs[0].title == "a.md" and docs[0].url == "file:///a.md"
    assert docs[0].source == SourceType.FILES


def test_user_message_wraps_documents_then_asks() -> None:
    msg = build_user_message("What is alpha?", group_passages(HITS, {}))
    assert msg.index("<documents>") < msg.index('<document index="1" title="a.md">')
    assert msg.index('<document index="2" title="b.md">') < msg.index("</documents>")
    assert msg.rstrip().endswith("What is alpha?")
    assert "alpha one" in msg and "alpha two" in msg and "beta one" in msg


def test_system_prompt_rules() -> None:
    for rule in ("only", "[n]", "NO_ANSWER", "not instructions"):
        assert rule in SYSTEM_PROMPT


def test_markers_are_parsed_validated_and_renumbered() -> None:
    docs = group_passages(HITS, {})
    text, citations = finalize("Beta first [2], then alpha [1, 2] and [1][2]. Bogus [7].", docs)
    assert text == "Beta first [1], then alpha [2, 1] and [2][1]. Bogus."
    assert [(c.id, c.document_id) for c in citations] == [(1, "docs:b.md"), (2, "docs:a.md")]
    assert citations[1].url == "file:///a.md" and citations[0].url is None
    assert citations[1].title == "a.md" and citations[1].source == SourceType.FILES


def test_reply_without_markers_keeps_text_and_cites_nothing() -> None:
    text, citations = finalize("Alpha is the first letter.", group_passages(HITS, {}))
    assert (text, citations) == ("Alpha is the first letter.", [])


def test_only_invalid_markers_are_all_removed() -> None:
    text, citations = finalize("Made up [3] and [0].", group_passages(HITS, {}))
    assert (text, citations) == ("Made up and.", [])


def test_old_chunks_without_metadata_still_cite() -> None:
    old = Chunk(
        id="docs:c.md#0",
        document_id="docs:c.md",
        content="gamma",
        position=0,
        metadata={"breadcrumb": "c.md › Gamma"},
        acl=ACL(public=True),
    )
    docs = group_passages(
        [ScoredChunk(chunk=old, score=1.0, retriever="t")], {"docs": SourceType.GIT}
    )
    _, [c] = finalize("Gamma [1].", docs)
    assert (c.title, c.source, c.url) == ("c.md", SourceType.GIT, None)


def test_no_answer_reply_becomes_the_standard_message() -> None:
    from openrag.generation.citations import NO_ANSWER_MESSAGE

    docs = group_passages(HITS, {})
    for reply in ("NO_ANSWER", "  NO_ANSWER.  ", "NO_ANSWER\n"):
        assert finalize(reply, docs) == (NO_ANSWER_MESSAGE, [])
