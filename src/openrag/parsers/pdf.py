"""PDF text extraction (spec 011, #9 first slice).

pypdf is an optional extra (``openrag[pdf]``) and is imported lazily: a source that
includes no PDFs never needs it, and a source that does gets a clear error if it is
missing. Pages are extracted in order and joined with a blank line so words from
different pages never run together.
"""

from __future__ import annotations

from pathlib import Path


class PdfParserUnavailable(RuntimeError):
    """pypdf is not installed; the message says how to install it."""


def extract_text(path: str | Path) -> str:
    """The text of a PDF file, pages in order, joined with a blank line.

    Returns ``""`` for a PDF with no text layer (a scan or an empty document); raises
    on a corrupt or encrypted file.
    """
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise PdfParserUnavailable(
            "PDF parsing needs the pdf extra: pip install 'openrag[pdf]'"
        ) from exc
    reader = PdfReader(str(path))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    text = "\n\n".join(p for p in pages if p)
    # Postgres rejects text fields containing NUL (psycopg DataError): a PDF's text
    # layer can carry them, so strip them here (review of #41, item 4).
    return text.replace("\x00", "")
