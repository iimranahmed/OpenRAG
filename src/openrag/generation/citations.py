"""Turn the model's reply into an answer whose markers all resolve (spec 003 FR-006)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from openrag.core.models import Citation
from openrag.generation.prompt import NO_ANSWER, DocumentBlock

NO_ANSWER_MESSAGE = "I couldn't find an answer to that in the sources available to you."

_MARKER = re.compile(r"(\s*)\[(\d+(?:\s*,\s*\d+)*)\]")


def finalize(reply: str, documents: Sequence[DocumentBlock]) -> tuple[str, list[Citation]]:
    """Drop markers that name no document, renumber the rest 1..m by first appearance,
    and build one citation per cited document. Citations only ever name documents
    that were given to the model."""
    if reply.strip().strip(".!").strip() == NO_ANSWER:
        return NO_ANSWER_MESSAGE, []
    by_number = {d.number: d for d in documents}
    renumber: dict[int, int] = {}

    def replace(match: re.Match[str]) -> str:
        kept: list[int] = []
        for raw in match.group(2).split(","):
            n = int(raw)
            if n in by_number:
                renumber.setdefault(n, len(renumber) + 1)
                if renumber[n] not in kept:
                    kept.append(renumber[n])
        if not kept:
            return ""
        return f"{match.group(1)}[{', '.join(str(k) for k in kept)}]"

    text = _MARKER.sub(replace, reply).strip()
    citations = [
        Citation(
            id=new,
            document_id=by_number[old].document_id,
            title=by_number[old].title,
            source=by_number[old].source,
            url=by_number[old].url,
        )
        for old, new in sorted(renumber.items(), key=lambda kv: kv[1])
    ]
    return text, citations
