"""Jira issues and comments as OpenRAG documents (spec 016, data-model.md).

People appear by display name only: email addresses are never put in content or
metadata (Jira may hide them from some users).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from openrag.connectors.atlassian.adf import adf_to_text
from openrag.core.models import ACL, Document, DocumentSelector, SourceType


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(value, fmt).astimezone(UTC)
        except ValueError:
            continue
    return None


def _name(value: Any, key: str = "name") -> str | None:
    return value.get(key) if isinstance(value, dict) and isinstance(value.get(key), str) else None


def _person(value: Any) -> str:
    return _name(value, "displayName") or "-"


def _links(fields: dict[str, Any]) -> list[dict[str, str]]:
    links = []
    for link in fields.get("issuelinks") or []:
        kind = _name(link.get("type")) or "link"
        for direction in ("outward", "inward"):
            other = link.get(f"{direction}Issue")
            if isinstance(other, dict) and isinstance(other.get("key"), str):
                links.append({"type": kind, "direction": direction, "key": other["key"]})
    return links


def comment_block(comment: dict[str, Any]) -> str:
    when = parse_time(comment.get("created"))
    date = when.date().isoformat() if when else "?"
    author = _person(comment.get("author"))
    return f"Comment by {author} on {date}:\n{adf_to_text(comment.get('body'))}"


def issue_document(
    source: str,
    base_url: str,
    issue: dict[str, Any],
    comments: list[dict[str, Any]],
    acl: ACL,
) -> Document:
    fields = issue["fields"]
    key = issue["key"]
    summary = fields.get("summary") or ""
    labels = [x for x in fields.get("labels") or [] if isinstance(x, str)]
    components = [n for n in (_name(c) for c in fields.get("components") or []) if n]
    kind = _name(fields.get("issuetype")) or "-"
    status = _name(fields.get("status")) or "-"
    priority = _name(fields.get("priority")) or "-"
    reporter, assignee = _person(fields.get("reporter")), _person(fields.get("assignee"))
    header = [
        f"{key}: {summary}",
        f"Type: {kind} · Status: {status} · Priority: {priority}",
        f"Reporter: {reporter} · Assignee: {assignee}",
    ]
    if labels:
        header.append("Labels: " + ", ".join(labels))
    if components:
        header.append("Components: " + ", ".join(components))
    parts = ["\n".join(header)]
    description = adf_to_text(fields.get("description"))
    if description:
        parts.append(f"## Description\n\n{description}")
    if comments:
        parts.append("## Comments\n\n" + "\n\n".join(comment_block(c) for c in comments))
    updated = parse_time(fields.get("updated"))
    return Document(
        id=f"{source}:{issue['id']}",
        source=SourceType.JIRA,
        source_name=source,
        title=f"{key}: {summary}",
        content="\n\n".join(parts),
        url=f"{base_url}/browse/{key}",
        metadata={
            "key": key,
            "project": _name(fields.get("project"), "key") or key.rsplit("-", 1)[0],
            "type": _name(fields.get("issuetype")),
            "status": _name(fields.get("status")),
            "priority": _name(fields.get("priority")),
            "labels": labels,
            "components": components,
            "reporter": _name(fields.get("reporter"), "displayName"),
            "assignee": _name(fields.get("assignee"), "displayName"),
            "links": _links(fields),
            "parent": _name(fields.get("parent"), "key"),
            "subtasks": [k for k in (_name(s, "key") for s in fields.get("subtasks") or []) if k],
            "attachments": [
                n for n in (_name(a, "filename") for a in fields.get("attachment") or []) if n
            ],
        },
        acl=acl,
        updated_at=updated or datetime.now(UTC),
        replaces=comment_documents(source, issue),
    )


def comment_document(
    source: str, base_url: str, issue: dict[str, Any], comment: dict[str, Any], acl: ACL
) -> Document:
    key = issue["key"]
    visibility = comment.get("visibility") or {}
    updated = parse_time(comment.get("updated") or comment.get("created"))
    return Document(
        id=comment_id(source, issue, comment),
        source=SourceType.JIRA,
        source_name=source,
        title=f"{key} comment {comment['id']}",
        content=comment_block(comment),
        url=f"{base_url}/browse/{key}?focusedCommentId={comment['id']}",
        metadata={
            "issue_key": key,
            "issue_id": str(issue["id"]),
            "project": _name((issue.get("fields") or {}).get("project"), "key")
            or key.rsplit("-", 1)[0],
            "visibility": {"type": visibility.get("type"), "value": visibility.get("value")},
        },
        acl=acl,
        updated_at=updated or datetime.now(UTC),
    )


def comment_id(source: str, issue: dict[str, Any], comment: dict[str, Any]) -> str:
    return f"{source}:{issue['id']}#comment-{comment['id']}"


def comment_documents(source: str, issue: dict[str, Any]) -> DocumentSelector:
    """Every separate comment document of an issue. Writing the issue (or withdrawing
    it) replaces them all; the comments still restricted are yielded again after it, so
    one that was deleted or re-restricted out of the connector's sight goes (review 3)."""
    return DocumentSelector(source_name=source, id_prefix=f"{source}:{issue['id']}#comment-")


def project_documents(source: str, key: str) -> DocumentSelector:
    """Every issue and comment document of a project (issues and comments record it)."""
    return DocumentSelector(source_name=source, id_prefix=f"{source}:", metadata={"project": key})


def withdrawal(source: str, document_id: str, replaces: DocumentSelector | None = None) -> Document:
    """Replaces an earlier copy with nothing (FR-009a): no content, visible to no one.
    With ``replaces``, every stored document it matches goes too."""
    return Document(
        id=document_id,
        source=SourceType.JIRA,
        source_name=source,
        title="(withdrawn)",
        content="",
        metadata={"withdrawn": True},
        acl=ACL(),
        replaces=replaces,
    )
