"""Heading-aware text chunker for Markdown and plain text.

Splits on Markdown headings first, then packs paragraphs up to max_chars, keeping the
heading breadcrumb on every chunk so it stays meaningful on its own.
"""

from __future__ import annotations

import re

from openrag.core.models import Chunk, Document

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


class TextChunker:
    def __init__(self, max_chars: int = 1500) -> None:
        self.max_chars = max_chars

    def _sections(self, text: str) -> list[tuple[list[str], str]]:
        sections: list[tuple[list[str], str]] = []
        trail: list[str] = []
        buf: list[str] = []
        for line in text.splitlines():
            m = _HEADING.match(line)
            if m:
                if "\n".join(buf).strip():
                    sections.append((list(trail), "\n".join(buf).strip()))
                buf = []
                level = len(m.group(1))
                trail = trail[: level - 1] + [m.group(2).strip()]
            else:
                buf.append(line)
        if "\n".join(buf).strip():
            sections.append((list(trail), "\n".join(buf).strip()))
        return sections

    def _pack(self, body: str) -> list[str]:
        parts: list[str] = []
        current = ""
        for para in re.split(r"\n\s*\n", body):
            para = para.strip()
            if not para:
                continue
            while len(para) > self.max_chars:  # hard-split oversized paragraphs
                if current:
                    parts.append(current)
                    current = ""
                parts.append(para[: self.max_chars])
                para = para[self.max_chars :]
            if current and len(current) + len(para) + 2 > self.max_chars:
                parts.append(current)
                current = para
            else:
                current = f"{current}\n\n{para}" if current else para
        if current:
            parts.append(current)
        return parts

    def chunk(self, document: Document) -> list[Chunk]:
        chunks: list[Chunk] = []
        for trail, body in self._sections(document.content):
            breadcrumb = " › ".join([document.title, *trail])
            for piece in self._pack(body):
                chunks.append(
                    Chunk(
                        id=f"{document.id}#{len(chunks)}",
                        document_id=document.id,
                        content=piece,
                        position=len(chunks),
                        parent_id=document.id,
                        metadata={
                            **document.metadata,
                            "breadcrumb": breadcrumb,
                            # For citations (spec 003): who the passage came from.
                            "title": document.title,
                            "url": document.url,
                            "source": str(document.source),
                            "source_name": document.source_name,
                        },
                        acl=document.acl,
                    )
                )
        return chunks
