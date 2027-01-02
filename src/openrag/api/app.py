"""HTTP API.

Every endpoint except /v1/health runs as a caller resolved by ``openrag.auth`` (spec 017,
ADR 0014): ``auth.mode: secured`` proves it with a provider token or client secret;
``auth.mode: dev`` trusts the X-OpenRAG-User / X-OpenRAG-Groups headers and is for local
use only. Sync state (where each source's last sync stopped) is stored with the index,
so it survives restarts when the index does (spec 006).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from openrag import __version__
from openrag.auth import Authenticator, AuthError, ProviderUnavailable, build_authenticator
from openrag.auth.errors import ADMIN_REQUIRED, RETRY_AFTER_SECONDS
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
from openrag.worker.pipeline import SyncResult, ingest, source_settings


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


async def caller(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_openrag_user: Annotated[str, Header()] = "anonymous",
    x_openrag_groups: Annotated[str, Header()] = "",
) -> Principal:
    """The verified caller (spec 017); the X-OpenRAG-* headers count only in dev mode."""
    authenticator: Authenticator = request.app.state.authenticator
    return await authenticator.authenticate(authorization, x_openrag_user, x_openrag_groups)


async def admin_caller(who: Annotated[Principal, Depends(caller)]) -> Principal:
    """An administrator (spec 017 US4): 403 for anyone else; dev mode makes everyone one."""
    if not who.admin:
        raise HTTPException(403, ADMIN_REQUIRED)
    return who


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


def create_app(
    config: OpenRAGConfig | None = None,
    llm: LLM | None = None,
    authenticator: Authenticator | None = None,
) -> FastAPI:
    config = config or load_config()
    # Refuses to start without an `auth` section; never contacts the provider (spec 017).
    authenticator = authenticator or build_authenticator(config)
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
            yield
        finally:
            for store in index.writers:
                if hasattr(store, "close"):
                    await store.close()
            if hasattr(llm, "close"):
                await llm.close()
            await authenticator.aclose()

    app = FastAPI(title="OpenRAG", version=__version__, lifespan=lifespan)

    @app.exception_handler(AuthError)
    async def unauthenticated(_: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse(
            {"detail": exc.reason},
            status_code=401,
            headers={"WWW-Authenticate": exc.www_authenticate()},
        )

    @app.exception_handler(ProviderUnavailable)
    async def provider_unavailable(_: Request, exc: ProviderUnavailable) -> JSONResponse:
        return JSONResponse(
            {"detail": str(exc)},
            status_code=503,
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        )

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
    app.state.authenticator = authenticator

    def cfg(request: Request) -> OpenRAGConfig:
        return request.app.state.config  # type: ignore[no-any-return]

    def states(request: Request) -> SyncStateStore:
        return request.app.state.sync_state  # type: ignore[no-any-return]

    @app.get("/v1/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__, "auth": authenticator.mode}

    @app.get("/v1/sources")
    async def list_sources(
        request: Request, _: Annotated[Principal, Depends(admin_caller)]
    ) -> list[SourceInfo]:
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
                    name=s.name, type=s.type, cursor=st.cursor if st else None, last_sync=last
                )
            )
        return out

    @app.post("/v1/sources/{name}/sync")
    async def sync_source(
        name: str,
        request: Request,
        _: Annotated[Principal, Depends(admin_caller)],
        full: bool = False,
    ) -> SyncResult:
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
                since = previous.cursor if previous and previous.settings == settings else None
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
        document_id: str, request: Request, who: Annotated[Principal, Depends(caller)]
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
        body: SearchRequest, request: Request, who: Annotated[Principal, Depends(caller)]
    ) -> list[ScoredChunk]:
        return await request.app.state.retriever.search(body.query, who, body.top_k)  # type: ignore[no-any-return]

    @app.post("/v1/query")
    async def query(
        body: QueryRequest, request: Request, who: Annotated[Principal, Depends(caller)]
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
