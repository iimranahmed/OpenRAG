"""HTTP API.

Dev-mode note: identity comes from the X-OpenRAG-User / X-OpenRAG-Groups headers; real SSO
replaces them in Phase 2. Sync state (where each source's last sync stopped) is stored with
the index, so it survives restarts when the index does (spec 006). At startup, one warning
is logged per source whose last sync used other settings or that has no recorded sync;
`GET /v1/sources` shows the same as `settings_applied` (spec 018).
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints

from openrag import __version__
from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.connectors.errors import SourceUnavailable
from openrag.core.config import OpenRAGConfig, load_config
from openrag.core.interfaces import (
    LLM,
    SyncInProgress,
    SyncInterrupted,
    SyncState,
    SyncStateStore,
)
from openrag.core.models import Answer, Chunk, Principal, ScoredChunk
from openrag.generation.answerer import Answerer
from openrag.generation.errors import (
    GenerationError,
    LLMNotConfigured,
    LLMRefused,
    LLMTimeout,
    LLMUnavailable,
)
from openrag.generation.factory import build_llm
from openrag.indexing.factory import build_index
from openrag.retrieval import HybridRetriever
from openrag.worker.pipeline import (
    SyncResult,
    ingest,
    settings_applied,
    source_settings,
    unapplied_sources,
    unapplied_warning,
)

log = logging.getLogger(__name__)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=10, ge=1, le=100)


class QueryRequest(BaseModel):
    # spec 003, data-model.md QueryRequest.question: 1-2,000 characters after trimming
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    sources: list[str] | None = None
    stream: bool = False


class DocumentResponse(BaseModel):
    """A document and its caller-visible chunks (spec 013)."""

    id: str
    chunks: list[Chunk]


class LastSync(BaseModel):
    """The last successful sync of a source (spec 006, contracts/sources-api.md)."""

    at: datetime
    documents: int
    chunks: int
    skipped: int


class SourceInfo(BaseModel):
    name: str
    type: str
    cursor: str | None = None
    last_sync: LastSync | None = None  # None: never synced, or the index was rebuilt since
    # Whether the last successful sync used the current settings (spec 018); when false,
    # content may still be indexed with other settings, access included, until a sync.
    settings_applied: bool


def principal(
    x_openrag_user: Annotated[str, Header()] = "anonymous",
    x_openrag_groups: Annotated[str, Header()] = "",
) -> Principal:
    groups = {g.strip() for g in x_openrag_groups.split(",") if g.strip()}
    return Principal(user_id=x_openrag_user, groups=groups)


def _status_for(error: GenerationError) -> int:
    if isinstance(error, LLMUnavailable):
        return error.status
    if isinstance(error, LLMNotConfigured):
        return 503
    if isinstance(error, LLMTimeout):
        return 504
    if isinstance(error, LLMRefused):
        return 422
    return 502


def create_app(config: OpenRAGConfig | None = None, llm: LLM | None = None) -> FastAPI:
    config = config or load_config()
    index = build_index(config)
    # Built without contacting the provider; credentials are checked on first use, so
    # startup, search and sync never depend on them (spec 003 FR-012).
    llm = llm or build_llm(config.llm)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        for store in index.writers:
            if hasattr(store, "open"):
                await store.open()
        try:
            # Say which sources still have content indexed with other settings (spec
            # 018). Reads only: no lock, no writes, no syncs (Principle IV).
            stored = await index.sync_state.all()
            for source, state in unapplied_sources(config.sources, stored):
                log.warning(unapplied_warning(source, state))
            yield
        finally:
            for store in index.writers:
                if hasattr(store, "close"):
                    await store.close()
            if hasattr(llm, "close"):
                await llm.close()

    app = FastAPI(title="OpenRAG", version=__version__, lifespan=lifespan)
    app.state.config = config
    app.state.writers = index.writers
    app.state.retriever = HybridRetriever(index.searchers, config.retrieval.top_k)
    app.state.answerer = Answerer(
        app.state.retriever,
        llm,
        {s.name: s.type for s in config.sources},
        config.generation,
        candidates=config.retrieval.top_k,
    )
    app.state.sync_state = index.sync_state

    def cfg(request: Request) -> OpenRAGConfig:
        return request.app.state.config  # type: ignore[no-any-return]

    def states(request: Request) -> SyncStateStore:
        return request.app.state.sync_state  # type: ignore[no-any-return]

    @app.get("/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/v1/sources")
    async def list_sources(request: Request) -> list[SourceInfo]:
        stored = await states(request).all()
        out = []
        for s in cfg(request).sources:
            st = stored.get(s.name)
            last = (
                LastSync(
                    at=st.synced_at, documents=st.documents, chunks=st.chunks, skipped=st.skipped
                )
                if st and st.synced_at
                else None
            )
            out.append(
                SourceInfo(
                    name=s.name,
                    type=s.type,
                    cursor=st.cursor if st else None,
                    last_sync=last,
                    settings_applied=settings_applied(s, st),
                )
            )
        return out

    @app.post("/v1/sources/{name}/sync")
    async def sync_source(name: str, request: Request, full: bool = False) -> SyncResult:
        source = next((s for s in cfg(request).sources if s.name == name), None)
        if source is None:
            raise HTTPException(404, f"Unknown source '{name}'")
        store = states(request)
        try:
            connector = build_connector(source)
            settings = source_settings(source)
            async with store.lock(name) as lease:
                previous = None if full else await store.get(name)
                # A cursor is only valid for the settings it was made with: after a change
                # to path, include, access or OpenRAG's indexing, sync everything again.
                since = previous.cursor if previous and settings_applied(source, previous) else None
                result = await ingest(connector, TextChunker(), request.app.state.writers, since)
                # Saved only after a successful sync: a failure keeps the previous position.
                await lease.save(
                    SyncState(
                        source=name,
                        cursor=result.cursor,
                        documents=result.documents,
                        chunks=result.chunks,
                        skipped=result.skipped_count,
                        settings=settings,
                    )
                )
        except NotImplementedError as exc:
            raise HTTPException(501, str(exc)) from exc
        except SourceUnavailable as exc:  # spec 004: say what to fix; state stays as it was
            raise HTTPException(409, str(exc)) from None
        except SyncInProgress as exc:  # 423, not 409: callers can tell it from the above
            raise HTTPException(423, f"A sync of source '{name}' is already in progress") from exc
        except SyncInterrupted as exc:
            raise HTTPException(503, str(exc)) from None
        return result

    @app.get("/v1/documents/{document_id:path}", response_model=DocumentResponse)
    async def get_document(
        document_id: str, request: Request, who: Annotated[Principal, Depends(principal)]
    ) -> DocumentResponse:
        """A document and its chunks the caller may see (spec 013).

        404 when the id is unknown or nothing in it is visible to the caller — the same
        response, so a hidden document cannot be told apart from a missing one.
        """
        stores = request.app.state.writers
        chunks = []
        for store in stores:
            chunks = await store.document_chunks(document_id, who)
            if chunks:
                break
        if not chunks:
            raise HTTPException(404, "Document not found")
        return DocumentResponse(id=document_id, chunks=chunks)

    @app.post("/v1/search")
    async def search(
        body: SearchRequest, request: Request, who: Annotated[Principal, Depends(principal)]
    ) -> list[ScoredChunk]:
        return await request.app.state.retriever.search(body.query, who, body.top_k)  # type: ignore[no-any-return]

    @app.post("/v1/query")
    async def query(
        body: QueryRequest, request: Request, who: Annotated[Principal, Depends(principal)]
    ) -> Answer:
        answerer: Answerer = request.app.state.answerer
        if body.stream:  # spec 003 FR-013; data-model.md QueryRequest.stream
            raise HTTPException(
                400,
                "Streaming is not supported yet (see issue #30); retry without 'stream'",
            )
        if body.sources:
            known = {s.name for s in cfg(request).sources}
            unknown = [s for s in body.sources if s not in known]
            if unknown:
                raise HTTPException(400, f"Unknown source(s): {', '.join(unknown)}")
        try:
            return await answerer.answer(body.question, who, body.sources)
        except GenerationError as exc:  # never a partial answer (contracts/query-api.md)
            raise HTTPException(_status_for(exc), str(exc)) from None

    return app
