"""`openrag` command-line interface."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated, NoReturn

import httpx
import typer
from pydantic import ValidationError

from openrag import __version__
from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.connectors.errors import SourceUnavailable
from openrag.core.config import AccessConfig, ConfigFileError, SourceConfig, load_config
from openrag.core.interfaces import ChunkStore
from openrag.core.models import Principal, SourceType
from openrag.embeddings import HashEmbedder
from openrag.indexing import InMemoryKeywordStore, InMemoryVectorStore
from openrag.retrieval import HybridRetriever
from openrag.worker.pipeline import ingest

OLLAMA_PORT = 11434  # Ollama's port; `openrag models` lists the models it must serve

app = typer.Typer(help="OpenRAG: permission-aware RAG over your organization's knowledge.")


def _fail(message: str) -> NoReturn:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code=1)


@app.command()
def version() -> None:
    """Print the OpenRAG version."""
    typer.echo(__version__)


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000, reload: bool = False) -> None:
    """Run the API server."""
    import uvicorn

    try:  # check the configuration first, so a mistake is one line, not a traceback
        load_config()
    except (ConfigFileError, ValidationError) as exc:
        _fail(str(exc))
    uvicorn.run("openrag.api.app:create_app", factory=True, host=host, port=port, reload=reload)


@app.command()
def sources(
    config: Annotated[
        Path | None, typer.Option(help="Config file (default: $OPENRAG_CONFIG or openrag.yaml)")
    ] = None,
) -> None:
    """List sources configured in openrag.yaml."""
    try:
        cfg = load_config(config)
    except (ConfigFileError, ValidationError) as exc:  # spec 004: a message, not a traceback
        _fail(str(exc))
    for s in cfg.sources:
        typer.echo(f"{s.name}\t{s.type}")


def _served_by_ollama(provider: str, base_url: str) -> bool:
    return provider == "openai" and httpx.URL(base_url).port == OLLAMA_PORT


@app.command()
def models(
    config: Annotated[
        Path | None, typer.Option(help="Config file (default: $OPENRAG_CONFIG or openrag.yaml)")
    ] = None,
) -> None:
    """Print the chat and embedding models a local Ollama server must have (used by
    `make models`). Models of other providers (Claude, hosted APIs, hash) are left out."""
    try:
        cfg = load_config(config)
    except (ConfigFileError, ValidationError) as exc:
        _fail(str(exc))
    for model_config in (cfg.llm, cfg.embeddings):
        if _served_by_ollama(model_config.provider, model_config.base_url):
            typer.echo(model_config.model)


@app.command()
def search(
    query: str,
    path: Annotated[Path, typer.Option(help="Directory to index on the fly")],
    source_type: SourceType = SourceType.FILES,
    top_k: int = 5,
) -> None:
    """Index a local directory in memory and run a hybrid search over it (dev tool)."""

    async def run() -> None:
        stores: list[ChunkStore] = [InMemoryKeywordStore(), InMemoryVectorStore(HashEmbedder())]
        conn = build_connector(
            SourceConfig(
                type=source_type,
                name=path.name,
                options={"path": str(path)},
                # In-memory index inside this process: only the person running it can query it.
                access=AccessConfig(public=True),
            )
        )
        result = await ingest(conn, TextChunker(), stores)
        typer.echo(f"indexed {result.documents} documents / {result.chunks} chunks\n")
        retriever = HybridRetriever(stores)
        for hit in await retriever.search(query, Principal(user_id="cli"), top_k):
            crumb = hit.chunk.metadata.get("breadcrumb", hit.chunk.document_id)
            typer.echo(f"[{hit.score:.4f}] {crumb}\n    {hit.chunk.content[:160]!r}\n")

    try:
        asyncio.run(run())
    except SourceUnavailable as exc:  # spec 004: a message, not a traceback
        _fail(f"Folder {exc.path} {exc.reason}")  # the ad-hoc source has no real name


if __name__ == "__main__":
    app()
