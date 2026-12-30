"""Turn the model's reply into an answer whose markers all resolve (spec 003 FR-006)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from openrag.core.models import Citation
from openrag.generation.prompt import NO_ANSWER, DocumentBlock

NO_ANSWER_MESSAGE = "I couldn't find an answer to that in the sources available to you."

# A bracketed list of numbers. Citations are numbered from 1, so a list of only zeros
# (e.g. `items[0]` in prose) is left as written; in a mixed list like [1,0] the 0 is just
# an invalid entry and is dropped (review of #31).
_MARKER = re.compile(r"(\s*)\[(\d+(?:\s*,\s*\d+)*)\]")
# Code is copied as is: `inline code` and ``` fenced blocks ``` never hold citations,
# so `items[0]` survives (review of #31).
_CODE = re.compile(r"```.*?```|`[^`\n]+`", re.S)  # only properly closed code counts
# NO_ANSWER at the start, maybe emphasised, then the end, punctuation, "(" or a new line.
_NO_ANSWER_LEAD = re.compile(
    r"^[\s*_`]*" + NO_ANSWER + r"\b[*_`]*(?:\s*$|\s*[-:.,(\u2013\u2014]|[ \t]*\r?\n)"
)


def _is_no_answer(reply: str) -> bool:
    """`NO_ANSWER`, also emphasised or followed by an explanation."""
    return bool(_NO_ANSWER_LEAD.match(reply.strip()))


def finalize(reply: str, documents: Sequence[DocumentBlock]) -> tuple[str, list[Citation]]:
    """Drop markers that name no document, renumber the rest 1..m by first appearance,
    and build one citation per cited document. Citations only ever name documents
    that were given to the model."""
    if _is_no_answer(reply):
        return NO_ANSWER_MESSAGE, []
    by_number = {d.number: d for d in documents}
    renumber: dict[int, int] = {}

    def replace(match: re.Match[str]) -> str:
        numbers = [int(raw) for raw in match.group(2).split(",")]
        if not any(numbers):  # only zeros: not a citation (e.g. items[0])
            return match.group(0)
        kept: list[int] = []
        for n in numbers:
            if n in by_number:
                renumber.setdefault(n, len(renumber) + 1)
                if renumber[n] not in kept:
                    kept.append(renumber[n])
        if not kept:
            return ""
        return f"{match.group(1)}[{', '.join(str(k) for k in kept)}]"

    parts: list[str] = []
    pos = 0
    for code in _CODE.finditer(reply):
        parts.append(_MARKER.sub(replace, reply[pos : code.start()]))
        parts.append(code.group(0))
        pos = code.end()
    parts.append(_MARKER.sub(replace, reply[pos:]))
    text = "".join(parts).strip()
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
