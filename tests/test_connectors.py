import subprocess
from pathlib import Path

import pytest

from openrag.chunking import TextChunker
from openrag.connectors import build_connector
from openrag.core.config import AccessConfig, SourceConfig
from openrag.core.models import ACL, SourceType
from openrag.indexing import InMemoryKeywordStore
from openrag.worker.pipeline import ingest


async def test_files_connector_and_incremental_sync(docs_dir: Path) -> None:
    conn = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(docs_dir)},
            access=AccessConfig(public=True),
        )
    )
    store = InMemoryKeywordStore()

    first = await ingest(conn, TextChunker(), [store])
    assert first.documents == 2  # .bin is excluded by default include patterns
    assert first.chunks == 3

    second = await ingest(conn, TextChunker(), [store], since=first.cursor)
    assert second.documents == 0
    assert len(store) == 3


async def test_reingest_replaces_old_chunks(docs_dir: Path) -> None:
    conn = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(docs_dir)},
            access=AccessConfig(public=True),
        )
    )
    store = InMemoryKeywordStore()
    await ingest(conn, TextChunker(), [store])
    await ingest(conn, TextChunker(), [store])
    assert len(store) == 3


ACCESS_CASES = [
    ({"users": ["alice"]}, ACL(users={"alice"})),
    ({"groups": ["payments"]}, ACL(groups={"payments"})),
    ({"users": ["alice"], "groups": ["payments"]}, ACL(users={"alice"}, groups={"payments"})),
    ({"public": True}, ACL(public=True)),
]


@pytest.mark.parametrize(("access", "expected"), ACCESS_CASES)
async def test_files_connector_stamps_configured_access(
    docs_dir: Path, access: dict[str, object], expected: ACL
) -> None:
    conn = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(docs_dir)},
            access=AccessConfig(**access),  # type: ignore[arg-type]
        )
    )
    docs = [d async for d in conn.fetch()]
    assert docs and all(d.acl == expected for d in docs)


@pytest.mark.parametrize(("access", "expected"), ACCESS_CASES)
async def test_git_connector_stamps_configured_access(
    docs_dir: Path, access: dict[str, object], expected: ACL
) -> None:
    subprocess.run(["git", "init", "-q", str(docs_dir)], check=True)
    subprocess.run(["git", "-C", str(docs_dir), "add", "payments.md"], check=True)
    conn = build_connector(
        SourceConfig(
            type=SourceType.GIT,
            name="repo",
            options={"path": str(docs_dir)},
            access=AccessConfig(**access),  # type: ignore[arg-type]
        )
    )
    docs = [d async for d in conn.fetch()]
    assert [d.title for d in docs] == ["payments.md"]  # tracked files only
    assert all(d.acl == expected for d in docs)


# --- US3: the sync cursor carries an access fingerprint (FR-007, data-model.md Sync cursor)


def files_conn(path: Path, **access: object):  # type: ignore[no-untyped-def]
    return build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(path)},
            access=AccessConfig(**access),  # type: ignore[arg-type]
        )
    )


async def test_cursor_carries_the_access_fingerprint(docs_dir: Path) -> None:
    access = AccessConfig(groups={"payments"})
    conn = files_conn(docs_dir, groups=["payments"])
    result = await ingest(conn, TextChunker(), [InMemoryKeywordStore()])
    assert result.cursor is not None
    assert result.cursor.endswith(f"|access={access.fingerprint()}")


async def test_same_access_syncs_incrementally(docs_dir: Path) -> None:
    first = await ingest(files_conn(docs_dir, public=True), TextChunker(), [InMemoryKeywordStore()])
    again = files_conn(docs_dir, public=True)
    assert [d async for d in again.fetch(since=first.cursor)] == []


async def test_changed_access_re_emits_every_file_with_the_new_acl(docs_dir: Path) -> None:
    first = await ingest(files_conn(docs_dir, public=True), TextChunker(), [InMemoryKeywordStore()])
    changed = files_conn(docs_dir, groups=["payments"])  # no file touched
    docs = [d async for d in changed.fetch(since=first.cursor)]
    assert len(docs) == first.documents == 2
    assert all(d.acl == ACL(groups={"payments"}) for d in docs)
    assert changed.cursor() != first.cursor


@pytest.mark.parametrize("old_cursor", ["9999999999.0", "1798368988.6517031"])
async def test_cursor_without_fingerprint_re_emits_every_file(
    docs_dir: Path, old_cursor: str
) -> None:
    """Cursors from before spec 001 hold only a timestamp: treat them as a full sync."""
    docs = [d async for d in files_conn(docs_dir, public=True).fetch(since=old_cursor)]
    assert len(docs) == 2


async def test_no_cursor_emits_every_file(docs_dir: Path) -> None:
    assert len([d async for d in files_conn(docs_dir, public=True).fetch(since=None)]) == 2


# --- Spec 004 US3 (#28): whole-source problems fail the sync clearly


def _conn(stype: SourceType, path: Path):  # type: ignore[no-untyped-def]
    return build_connector(
        SourceConfig(
            type=stype, name="src", options={"path": str(path)}, access=AccessConfig(public=True)
        )
    )


async def _first(conn) -> list[object]:  # type: ignore[no-untyped-def]
    return [d async for d in conn.fetch()]


@pytest.mark.parametrize("stype", [SourceType.FILES, SourceType.GIT])
async def test_missing_source_path_is_reported(tmp_path: Path, stype: SourceType) -> None:
    from openrag.connectors.errors import SourceUnavailable

    missing = tmp_path / "gone"
    with pytest.raises(SourceUnavailable) as exc:
        await _first(_conn(stype, missing))
    assert (exc.value.source, exc.value.reason) == ("src", "does not exist")
    assert str(missing) in str(exc.value) and "Source 'src'" in str(exc.value)


@pytest.mark.parametrize("stype", [SourceType.FILES, SourceType.GIT])
async def test_source_path_that_is_a_file_is_reported(tmp_path: Path, stype: SourceType) -> None:
    from openrag.connectors.errors import SourceUnavailable

    f = tmp_path / "notes.md"
    f.write_text("x")
    with pytest.raises(SourceUnavailable, match="is not a folder"):
        await _first(_conn(stype, f))


@pytest.mark.skipif(
    hasattr(__import__("os"), "geteuid") and __import__("os").geteuid() == 0, reason="root"
)
async def test_unreadable_source_folder_is_reported(tmp_path: Path) -> None:
    from openrag.connectors.errors import SourceUnavailable

    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "a.md").write_text("x")
    locked.chmod(0)
    try:
        with pytest.raises(SourceUnavailable, match="cannot be read"):
            await _first(_conn(SourceType.FILES, locked))
    finally:
        locked.chmod(0o755)


async def test_git_source_on_a_plain_folder_is_reported(tmp_path: Path) -> None:
    from openrag.connectors.errors import SourceUnavailable

    (tmp_path / "a.md").write_text("x")
    with pytest.raises(SourceUnavailable, match="is not a Git repository") as exc:
        await _first(_conn(SourceType.GIT, tmp_path))
    assert "fatal" in exc.value.reason  # git's own one-line message


async def test_missing_git_binary_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openrag.connectors import git as git_module
    from openrag.connectors.errors import SourceUnavailable

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    def no_git(*args: object, **kwargs: object) -> object:
        raise FileNotFoundError(2, "No such file or directory", "git")

    monkeypatch.setattr(git_module.subprocess, "run", no_git)
    with pytest.raises(SourceUnavailable, match="Git is required"):
        await _first(_conn(SourceType.GIT, tmp_path))


async def test_empty_folder_and_empty_repo_sync_zero_documents(tmp_path: Path) -> None:
    folder, repo = tmp_path / "empty", tmp_path / "repo"
    folder.mkdir()
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    assert await _first(_conn(SourceType.FILES, folder)) == []
    assert await _first(_conn(SourceType.GIT, repo)) == []


# --- Spec 002: skipping binary and unreadable files


@pytest.mark.parametrize("stype", [SourceType.JIRA, SourceType.CONFLUENCE, SourceType.DATABASE])
def test_connectors_without_skips_report_none(stype: SourceType) -> None:
    assert build_connector(SourceConfig(type=stype, name="x")).skipped() == []


def test_files_connector_reports_no_skips_before_a_fetch(docs_dir: Path) -> None:
    assert files_conn(docs_dir, public=True).skipped() == []
