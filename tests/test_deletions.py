"""Spec 010 (#6): chunks of documents deleted at the source are removed on the next sync."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import PUBLIC_TEXT, RESTRICTED_TEXT

from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.core.config import AccessConfig, SourceConfig
from openrag.core.models import ACL, Chunk, Principal, SkippedFile, SourceType
from openrag.embeddings import HashEmbedder
from openrag.indexing import InMemoryKeywordStore, InMemoryVectorStore
from openrag.worker.pipeline import SyncResult, ingest


def files_source(name: str, path: Path, **access: object) -> SourceConfig:
    return SourceConfig(
        type=SourceType.FILES,
        name=name,
        options={"path": str(path)},
        access=AccessConfig(**access),  # type: ignore[arg-type]
    )


async def test_deleted_file_is_removed_from_every_store(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "keep.md").write_text("# Keep\n\nkeep this text")
    (folder / "gone.md").write_text("# Gone\n\nremoved text here")
    stores = [InMemoryKeywordStore(), InMemoryVectorStore(HashEmbedder())]

    first = await ingest(
        build_connector(files_source("docs", folder, public=True)), TextChunker(), stores
    )
    assert first.documents == 2 and first.deleted == 0

    (folder / "gone.md").unlink()
    second = await ingest(
        build_connector(files_source("docs", folder, public=True)),
        TextChunker(),
        stores,
        since=first.cursor,
    )
    assert second.documents == 0
    assert second.deleted == 1
    for store in stores:
        hits = await store.search("removed text here", Principal(user_id="bob"), 10)
        assert all("removed text here" not in h.chunk.content for h in hits)
        hits = await store.search("keep this text", Principal(user_id="bob"), 10)
        assert any("keep this text" in h.chunk.content for h in hits)


async def test_renamed_file_removes_the_old_id_and_indexes_the_new(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "old.md").write_text("# Old\n\nrename me")
    stores = [InMemoryKeywordStore()]
    await ingest(build_connector(files_source("docs", folder, public=True)), TextChunker(), stores)

    (folder / "old.md").rename(folder / "new.md")
    result = await ingest(
        build_connector(files_source("docs", folder, public=True)), TextChunker(), stores
    )
    assert result.deleted == 1 and result.documents == 1
    assert await stores[0].document_ids() == {"docs:new.md"}


async def test_deletions_are_scoped_to_the_syncing_source(tmp_path: Path) -> None:
    alpha, beta = tmp_path / "alpha", tmp_path / "beta"
    for d in (alpha, beta):
        d.mkdir()
        (d / "notes.md").write_text("shared file name")
    stores = [InMemoryKeywordStore()]
    for name, d in (("alpha", alpha), ("beta", beta)):
        await ingest(build_connector(files_source(name, d, public=True)), TextChunker(), stores)

    (alpha / "notes.md").unlink()
    result = await ingest(
        build_connector(files_source("alpha", alpha, public=True)), TextChunker(), stores
    )
    assert result.deleted == 1
    assert await stores[0].document_ids() == {"beta:notes.md"}  # beta untouched


async def test_connector_that_cannot_enumerate_deletes_nothing(tmp_path: Path) -> None:
    """A connector without document_ids() (a stub/fake) must not infer deletions."""

    class NoEnumeration:
        name = "stub"

        async def fetch(self, since: str | None = None):  # type: ignore[no-untyped-def]
            if False:
                yield  # pragma: no cover

        def cursor(self) -> str | None:
            return None

        def skipped(self):  # type: ignore[no-untyped-def]
            return []

    store = InMemoryKeywordStore()
    await store.upsert(
        [
            Chunk(
                id="stub:a#0",
                document_id="stub:a",
                content="kept content",
                position=0,
                acl=ACL(public=True),
            )
        ]
    )
    result = await ingest(NoEnumeration(), TextChunker(), [store])
    assert result.deleted == 0
    assert await store.document_ids() == {"stub:a"}


async def test_a_failed_sync_deletes_nothing(tmp_path: Path) -> None:
    import shutil

    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text("alpha text")
    stores = [InMemoryKeywordStore()]
    await ingest(build_connector(files_source("docs", folder, public=True)), TextChunker(), stores)
    assert await stores[0].document_ids() == {"docs:a.md"}

    from openrag.connectors.errors import SourceUnavailable

    shutil.rmtree(folder)
    with pytest.raises(SourceUnavailable):
        await ingest(
            build_connector(files_source("docs", folder, public=True)), TextChunker(), stores
        )
    assert await stores[0].document_ids() == {"docs:a.md"}  # nothing deleted


async def test_unchanged_files_not_emitted_by_an_incremental_fetch_are_not_deleted(
    tmp_path: Path,
) -> None:
    """FR-006: a file that exists at the source but is not emitted by fetch() (an
    incremental sync skips unchanged files) must not be treated as deleted. The same
    rule covers files skipped as binary/unreadable once #29 lands."""
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text("alpha text")
    (folder / "b.md").write_text("beta text")
    store = InMemoryKeywordStore()
    src = files_source("docs", folder, public=True)
    first = await ingest(build_connector(src), TextChunker(), [store])
    assert await store.document_ids() == {"docs:a.md", "docs:b.md"}

    again = await ingest(build_connector(src), TextChunker(), [store], since=first.cursor)
    assert again.documents == 0 and again.deleted == 0
    assert await store.document_ids() == {"docs:a.md", "docs:b.md"}


async def test_two_sources_restricted_content_is_matched_correctly(tmp_path: Path) -> None:
    restricted, public = tmp_path / "restricted", tmp_path / "public"
    restricted.mkdir()
    public.mkdir()
    (restricted / "ledger.md").write_text(RESTRICTED_TEXT)
    (public / "lunch.md").write_text(PUBLIC_TEXT)
    store = InMemoryKeywordStore()
    for name, d, kw in (
        ("ledger", restricted, {"groups": ["payments"]}),
        ("lunch", public, {"public": True}),
    ):
        await ingest(build_connector(files_source(name, d, **kw)), TextChunker(), [store])
    (restricted / "ledger.md").unlink()
    result = await ingest(
        build_connector(files_source("ledger", restricted, groups=["payments"])),
        TextChunker(),
        [store],
    )
    assert result.deleted == 1
    assert await store.document_ids() == {"lunch:lunch.md"}


async def test_store_document_ids_prefix_filter() -> None:
    store = InMemoryVectorStore(HashEmbedder())
    await store.upsert(
        [
            Chunk(id="1", document_id="alpha:x", content="a", position=0, acl=ACL(public=True)),
            Chunk(id="2", document_id="beta:y", content="b", position=0, acl=ACL(public=True)),
        ]
    )
    assert await store.document_ids() == {"alpha:x", "beta:y"}
    assert await store.document_ids(prefix="alpha:") == {"alpha:x"}

    kw = InMemoryKeywordStore()
    await kw.upsert(
        [
            Chunk(id="1", document_id="alpha:x", content="a", position=0, acl=ACL(public=True)),
            Chunk(id="2", document_id="beta:y", content="b", position=0, acl=ACL(public=True)),
        ]
    )
    assert await kw.document_ids(prefix="beta:") == {"beta:y"}


# --- Review of #40: rename with a cursor, colon names, locked folders, vanishing root -----


async def test_rename_with_a_cursor_keeps_the_content(tmp_path: Path) -> None:
    """Review of #40, item 1: a rename keeps the mtime, so an incremental fetch skips the
    new id; the pipeline must emit it or the content disappears."""
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "old.md").write_text("# Old\n\nrename me please")
    store = InMemoryKeywordStore()
    first = await ingest(
        build_connector(files_source("docs", folder, public=True)), TextChunker(), [store]
    )
    (folder / "old.md").rename(folder / "new.md")
    result = await ingest(
        build_connector(files_source("docs", folder, public=True)),
        TextChunker(),
        [store],
        since=first.cursor,  # the incremental sync, as the API does
    )
    assert result.documents == 1 and result.deleted == 1
    assert await store.document_ids() == {"docs:new.md"}
    hits = await store.search("rename me please", Principal(user_id="bob"), 5)
    assert hits


def test_source_name_with_a_colon_is_rejected() -> None:
    """Review of #40, item 2: a colon in a source name makes one source's ids a prefix of
    another's (team vs team:hr)."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="must not contain ':'"):
        files_source("team:hr", Path("/tmp"), public=True)
    assert files_source("team-hr", Path("/tmp"), public=True).name == "team-hr"


async def test_unlistable_folder_does_not_count_as_deleted(tmp_path: Path) -> None:
    """Review of #40, item 3: documents under a folder that could not be listed are not
    treated as deleted (a permission problem is not a deletion)."""
    folder = tmp_path / "docs"
    (folder / "locked").mkdir(parents=True)
    (folder / "ok.md").write_text("keep me")
    (folder / "locked" / "secret.md").write_text("in the locked folder")
    store = InMemoryKeywordStore()
    await ingest(build_connector(files_source("docs", folder, public=True)), TextChunker(), [store])
    assert await store.document_ids() == {"docs:ok.md", "docs:locked/secret.md"}

    # Simulate the locked folder the way #29 reports it: a "locked/" skip entry.
    conn = build_connector(files_source("docs", folder, public=True))
    conn._skipped = [SkippedFile(path="locked/", reason="unreadable")]
    conn.document_ids = lambda: {"docs:ok.md"}  # type: ignore[method-assign]

    from openrag.worker.pipeline import _reconcile

    result = SyncResult(source="docs")
    await _reconcile(conn, TextChunker(), [store], result)
    assert result.deleted == 0
    assert "docs:locked/secret.md" in await store.document_ids()  # not deleted


async def test_document_ids_on_a_vanished_folder_raises(tmp_path: Path) -> None:
    """Review of #40, item 4: the root is checked before listing, so a folder that
    vanished mid-sync cannot wipe the source."""
    from openrag.connectors.errors import SourceUnavailable

    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text("alpha")
    conn = build_connector(files_source("docs", folder, public=True))
    conn._check_root()  # readable now
    folder.rmdir() if not list(folder.iterdir()) else None
    import shutil

    shutil.rmtree(folder)
    with pytest.raises(SourceUnavailable):
        conn.document_ids()
