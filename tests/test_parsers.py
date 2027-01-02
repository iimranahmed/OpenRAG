"""Spec 011 (#9, first slice): PDF text extraction via pypdf."""

from __future__ import annotations

import builtins
from pathlib import Path

import pytest
from conftest import make_pdf


def test_extract_text_reads_a_pdf(tmp_path: Path) -> None:
    from openrag.parsers.pdf import extract_text

    p = tmp_path / "doc.pdf"
    p.write_bytes(make_pdf(["Hello PDF retry policy"]))
    assert "Hello PDF retry policy" in extract_text(p)


def test_extract_text_joins_pages_in_order(tmp_path: Path) -> None:
    from openrag.parsers.pdf import extract_text

    p = tmp_path / "two.pdf"
    p.write_bytes(make_pdf(["First page alpha", "Second page beta"]))
    text = extract_text(p)
    assert text.index("First page alpha") < text.index("Second page beta")
    assert "\n\n" in text  # pages separated by a blank line (research R5)


def test_extract_text_returns_empty_for_a_pdf_with_no_text(tmp_path: Path) -> None:
    from openrag.parsers.pdf import extract_text

    p = tmp_path / "empty.pdf"
    p.write_bytes(make_pdf([""]))
    assert extract_text(p).strip() == ""


def test_missing_pypdf_gives_a_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from openrag.parsers import pdf as pdf_module
    from openrag.parsers.pdf import PdfParserUnavailable, extract_text

    p = tmp_path / "doc.pdf"
    p.write_bytes(make_pdf(["text"]))

    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        if name == "pypdf" or name.startswith("pypdf."):
            raise ImportError("No module named 'pypdf'")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(pdf_module, "PdfReader", None, raising=False)
    with pytest.raises(PdfParserUnavailable, match="openrag\\[pdf\\]"):
        extract_text(p)


async def test_no_pdf_means_pypdf_is_never_needed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Scenario 2 of US2: a source with no PDFs syncs fine even when pypdf is absent."""
    import sys

    from openrag.chunking import TextChunker
    from openrag.connectors import build_connector
    from openrag.core.config import AccessConfig, SourceConfig
    from openrag.core.models import SourceType
    from openrag.indexing import InMemoryKeywordStore
    from openrag.worker.pipeline import ingest

    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text("plain text")
    connector = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(folder)},
            access=AccessConfig(public=True),
        )
    )
    for name in [m for m in sys.modules if m == "pypdf" or m.startswith("pypdf.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "pypdf", None)  # any import of pypdf now raises
    result = await ingest(connector, TextChunker(), [InMemoryKeywordStore()])
    assert result.documents == 1
