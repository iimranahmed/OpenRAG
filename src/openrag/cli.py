"""`openrag` command-line interface."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer

from openrag import __version__
from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.core.config import SourceConfig, load_config
from openrag.core.models import Principal, SourceType
from openrag.indexing import InMemoryKeywordStore
from openrag.worker.pipeline import ingest

app = typer.Typer(help="OpenRAG: permission-aware RAG over your organization's knowledge.")


@app.command()
def version() -> None:
    """Print the OpenRAG version."""
    typer.echo(__version__)


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000, reload: bool = False) -> None:
    """Run the API server."""
    import uvicorn

    uvicorn.run("openrag.api.app:app", host=host, port=port, reload=reload)


@app.command()
def sources(config: Path = Path("openrag.yaml")) -> None:
    """List sources configured in openrag.yaml."""
    for s in load_config(config).sources:
        typer.echo(f"{s.name}\t{s.type}")


@app.command()
def search(
    query: str,
    path: Annotated[Path, typer.Option(help="Directory to index on the fly")],
    source_type: SourceType = SourceType.FILES,
    top_k: int = 5,
) -> None:
    """Index a local directory in memory and run a keyword search over it (dev tool)."""

    async def run() -> None:
        store = InMemoryKeywordStore()
        conn = build_connector(
            SourceConfig(type=source_type, name=path.name, options={"path": str(path)})
        )
        result = await ingest(conn, TextChunker(), [store])
        typer.echo(f"indexed {result.documents} documents / {result.chunks} chunks\n")
        for hit in await store.search(query, Principal(user_id="cli"), top_k):
            crumb = hit.chunk.metadata.get("breadcrumb", hit.chunk.document_id)
            typer.echo(f"[{hit.score:.2f}] {crumb}\n    {hit.chunk.content[:160]!r}\n")

    asyncio.run(run())


if __name__ == "__main__":
    app()
