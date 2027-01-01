"""Source-agnostic domain model shared by every pipeline stage."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, computed_field


class SourceType(StrEnum):
    FILES = "files"
    GIT = "git"
    GITHUB = "github"
    GITLAB = "gitlab"
    JIRA = "jira"
    CONFLUENCE = "confluence"
    NOTION = "notion"
    DATABASE = "database"
    WEB = "web"
    CUSTOM = "custom"


class Principal(BaseModel):
    """The identity a query runs as."""

    user_id: str
    groups: set[str] = Field(default_factory=set)


class ACL(BaseModel):
    """Access rules mirrored from the source system."""

    public: bool = False
    users: set[str] = Field(default_factory=set)
    groups: set[str] = Field(default_factory=set)

    def allows(self, principal: Principal) -> bool:
        return (
            self.public or principal.user_id in self.users or bool(self.groups & principal.groups)
        )


class DocumentSelector(BaseModel):
    """Stored documents of one source a connector replaces as a set (ADR 0013).

    Matches every document whose chunks carry ``source_name`` (the chunker records it),
    whose id starts with ``id_prefix``, and whose metadata holds each of ``metadata``'s
    values. It is how a connector withdraws documents it can no longer name one by one,
    e.g. a comment that vanished from its issue or the issues of a project it cannot
    read any more.
    """

    source_name: str
    id_prefix: str = ""
    metadata: dict[str, str] = Field(default_factory=dict)


class Document(BaseModel):
    """A normalized unit of content from a source (file, issue, page, table...)."""

    id: str
    source: SourceType
    source_name: str
    title: str
    content: str
    url: str | None = None
    mime_type: str = "text/plain"
    metadata: dict[str, Any] = Field(default_factory=dict)
    acl: ACL = Field(default_factory=ACL)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    # Deleted from every store before this document is written (ADR 0013); the
    # connector re-yields, after this one, whichever of them still exist.
    replaces: DocumentSelector | None = Field(default=None, exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def content_hash(self) -> str:
        """Stable hash used to skip re-processing unchanged content."""
        return hashlib.sha256(self.content.encode("utf-8")).hexdigest()


class Chunk(BaseModel):
    """A retrievable piece of a document, carrying its document's ACL."""

    id: str
    document_id: str
    content: str
    position: int
    parent_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    acl: ACL = Field(default_factory=ACL)
    embedding: list[float] | None = None
    entities: list[str] = Field(default_factory=list)


class ScoredChunk(BaseModel):
    chunk: Chunk
    score: float
    retriever: str


class Citation(BaseModel):
    id: int
    document_id: str
    title: str
    source: SourceType
    url: str | None = None


class Answer(BaseModel):
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    latency_ms: int = 0


class SkippedFile(BaseModel):
    """An item a connector left out of a sync (spec 002, data-model.md SkippedFile)."""

    path: str  # relative to the source root, "/"-separated
    reason: Literal["binary", "unreadable", "permission_unresolved"]  # last: spec 016


def in_sources(chunk: Chunk, sources: Sequence[str] | None) -> bool:
    """True if there is no source filter, or the chunk's document id is '<source>:...'."""
    return not sources or any(chunk.document_id.startswith(f"{s}:") for s in sources)


def matches(chunk: Chunk, selector: DocumentSelector) -> bool:
    """Whether a chunk belongs to a document the selector matches (ADR 0013)."""
    meta = chunk.metadata
    return (
        meta.get("source_name") == selector.source_name
        and chunk.document_id.startswith(selector.id_prefix)
        and all(meta.get(k) == v for k, v in selector.metadata.items())
    )
