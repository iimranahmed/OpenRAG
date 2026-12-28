from openrag.chunking import TextChunker
from openrag.core.models import ACL, Document, SourceType


def make_doc(content: str) -> Document:
    return Document(
        id="doc1",
        source=SourceType.FILES,
        source_name="s",
        title="guide.md",
        content=content,
        acl=ACL(groups={"eng"}),
    )


def test_splits_on_headings_with_breadcrumbs() -> None:
    chunks = TextChunker().chunk(make_doc("# A\n\nintro\n\n## B\n\ndetails\n\n# C\n\nmore"))
    assert [c.metadata["breadcrumb"] for c in chunks] == [
        "guide.md › A",
        "guide.md › A › B",
        "guide.md › C",
    ]
    assert all(c.acl.groups == {"eng"} for c in chunks)
    assert [c.position for c in chunks] == [0, 1, 2]


def test_packs_paragraphs_under_limit() -> None:
    body = "\n\n".join(["x" * 40] * 10)
    chunks = TextChunker(max_chars=100).chunk(make_doc(body))
    assert all(len(c.content) <= 100 for c in chunks)
    assert "".join(c.content.replace("\n", "") for c in chunks) == "x" * 400


def test_hard_splits_oversized_paragraph() -> None:
    chunks = TextChunker(max_chars=50).chunk(make_doc("y" * 120))
    assert [len(c.content) for c in chunks] == [50, 50, 20]


def test_chunks_carry_citation_metadata() -> None:
    doc = make_doc("# A\n\nintro")
    doc.url = "file:///docs/guide.md"
    [chunk] = TextChunker().chunk(doc)
    assert chunk.metadata["title"] == "guide.md"
    assert chunk.metadata["url"] == "file:///docs/guide.md"
    assert chunk.metadata["source"] == "files"
    assert chunk.metadata["source_name"] == "s"
    assert chunk.metadata["breadcrumb"] == "guide.md › A"
