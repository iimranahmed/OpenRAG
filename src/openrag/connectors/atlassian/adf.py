"""Atlassian Document Format (ADF) to plain text (spec 016, research R2).

Jira Cloud v3 returns descriptions and comment bodies as ADF JSON. This keeps the
words and a readable layout (paragraphs, list markers, table rows, link targets) and
drops what has no text (images, rules). It never raises: unknown or malformed nodes
contribute whatever text they contain.
"""

from __future__ import annotations

from typing import Any

_BLOCKS = {
    "doc",
    "paragraph",
    "heading",
    "bulletList",
    "orderedList",
    "listItem",
    "codeBlock",
    "blockquote",
    "table",
    "tableRow",
    "tableHeader",
    "tableCell",
    "panel",
    "expand",
    "nestedExpand",
    "layoutSection",
    "layoutColumn",
    "decisionList",
    "taskList",
}
_DROP = {"media", "mediaSingle", "mediaGroup", "mediaInline", "rule", "extension"}


def adf_to_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ""
    return _block(value).strip()


def _children(node: dict[str, Any]) -> list[dict[str, Any]]:
    content = node.get("content")
    if not isinstance(content, list):
        return []
    return [c for c in content if isinstance(c, dict)]


def _inline(node: dict[str, Any]) -> str:
    kind = node.get("type")
    attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
    assert isinstance(attrs, dict)
    if kind == "text":
        text = node.get("text")
        if not isinstance(text, str):
            return ""
        for mark in node.get("marks") or []:
            if isinstance(mark, dict) and mark.get("type") == "link":
                href = (mark.get("attrs") or {}).get("href")
                if isinstance(href, str) and href and href != text:
                    return f"{text} ({href})"
        return text
    if kind == "hardBreak":
        return "\n"
    if kind in ("mention", "status"):
        return str(attrs.get("text") or "")
    if kind == "emoji":
        return str(attrs.get("text") or attrs.get("shortName") or "")
    if kind in ("inlineCard", "blockCard", "embedCard"):
        return str(attrs.get("url") or "")
    if kind == "date":
        return str(attrs.get("timestamp") or "")
    if kind in _DROP:
        return ""
    if kind in _BLOCKS:
        return _block(node)
    return "".join(_inline(c) for c in _children(node))


def _block(node: dict[str, Any]) -> str:
    kind = node.get("type")
    children = _children(node)
    if kind in _DROP:
        return ""
    if kind in ("bulletList", "orderedList", "taskList", "decisionList"):
        lines = []
        for n, item in enumerate(children, start=1):
            marker = f"{n}. " if kind == "orderedList" else "- "
            body = "\n".join(_block(c) for c in _children(item)).strip() or _inline(item)
            lines.append(marker + body.replace("\n", "\n  "))
        return "\n".join(lines)
    if kind == "tableRow":
        return " | ".join(_block(c).replace("\n", " ") for c in children)
    if kind == "table":
        return "\n".join(_block(c) for c in children)
    if kind == "blockquote":
        inner = "\n\n".join(b for b in (_block(c) for c in children) if b)
        return "\n".join(f"> {line}" for line in inner.split("\n"))
    if kind in ("paragraph", "heading", "codeBlock"):
        return "".join(_inline(c) for c in children)
    if kind in _BLOCKS or kind is None or any(c.get("type") in _BLOCKS for c in children):
        parts = [
            _block(c) if c.get("type") in _BLOCKS or c.get("type") in _DROP else _inline(c)
            for c in children
        ]
        return "\n\n".join(p for p in (part.strip("\n") for part in parts) if p)
    return "".join(_inline(c) for c in children)
