"""Spec 016 (T006): Atlassian Document Format to plain text."""

from __future__ import annotations

from typing import Any

from openrag.connectors.atlassian.adf import adf_to_text


def doc(*content: dict[str, Any]) -> dict[str, Any]:
    return {"type": "doc", "version": 1, "content": list(content)}


def text(t: str, **kw: Any) -> dict[str, Any]:
    return {"type": "text", "text": t, **kw}


def para(*content: dict[str, Any]) -> dict[str, Any]:
    return {"type": "paragraph", "content": list(content)}


def test_empty_inputs() -> None:
    assert adf_to_text(None) == ""
    assert adf_to_text(doc()) == ""
    assert adf_to_text("already plain") == "already plain"


def test_paragraphs_headings_and_breaks() -> None:
    value = doc(
        {"type": "heading", "attrs": {"level": 2}, "content": [text("Steps")]},
        para(text("one"), {"type": "hardBreak"}, text("two")),
        para(text("three")),
    )
    assert adf_to_text(value) == "Steps\n\none\ntwo\n\nthree"


def test_lists_code_and_quotes() -> None:
    item = lambda t: {"type": "listItem", "content": [para(text(t))]}  # noqa: E731
    value = doc(
        {"type": "bulletList", "content": [item("a"), item("b")]},
        {"type": "orderedList", "content": [item("x"), item("y")]},
        {"type": "codeBlock", "attrs": {"language": "py"}, "content": [text("print(1)\nx = 2")]},
        {"type": "blockquote", "content": [para(text("quoted"))]},
    )
    assert adf_to_text(value) == "- a\n- b\n\n1. x\n2. y\n\nprint(1)\nx = 2\n\n> quoted"


def test_tables_become_rows() -> None:
    cell = lambda t: {"type": "tableCell", "content": [para(text(t))]}  # noqa: E731
    row = lambda *c: {"type": "tableRow", "content": [cell(x) for x in c]}  # noqa: E731
    value = doc({"type": "table", "content": [row("k", "v"), row("a", "1")]})
    assert adf_to_text(value) == "k | v\na | 1"


def test_inline_nodes() -> None:
    link = {"type": "link", "attrs": {"href": "https://x.test/runbook"}}
    value = doc(
        para(
            {"type": "mention", "attrs": {"id": "acc-1", "text": "@Alice"}},
            text(" see "),
            text("the runbook", marks=[link]),
            text(" "),
            {"type": "emoji", "attrs": {"shortName": ":smile:", "text": "😄"}},
            text(" "),
            {"type": "inlineCard", "attrs": {"url": "https://x.test/PAY-1"}},
            text(" "),
            {"type": "status", "attrs": {"text": "DONE"}},
        )
    )
    assert adf_to_text(value) == (
        "@Alice see the runbook (https://x.test/runbook) 😄 https://x.test/PAY-1 DONE"
    )


def test_unknown_nodes_keep_their_text_and_media_is_dropped() -> None:
    value = doc(
        {"type": "panel", "content": [para(text("inside a panel"))]},
        {"type": "somethingNew", "content": [text("future text")]},
        {"type": "mediaSingle", "content": [{"type": "media", "attrs": {"id": "m"}}]},
        {"type": "rule"},
        {"type": "weird"},
    )
    assert adf_to_text(value) == "inside a panel\n\nfuture text"


def test_malformed_values_do_not_raise() -> None:
    assert adf_to_text({"type": "doc", "content": "oops"}) == ""
    assert adf_to_text({"content": [{"text": 5}, 7, None]}) == ""
    assert adf_to_text(42) == ""
