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


PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"


def _git_repo(path: Path, files: dict[str, bytes]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    for name, data in files.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    return path


def git_conn(path: Path):  # type: ignore[no-untyped-def]
    return build_connector(
        SourceConfig(
            type=SourceType.GIT,
            name="repo",
            options={"path": str(path)},
            access=AccessConfig(public=True),
        )
    )


async def test_git_repo_with_a_png_indexes_only_text(tmp_path: Path) -> None:
    from openrag.core.models import SkippedFile

    repo = _git_repo(
        tmp_path / "r", {"notes.md": b"# Notes\n\nThe quokka ledger.\n", "logo.png": PNG}
    )
    conn = git_conn(repo)
    docs = [d async for d in conn.fetch()]
    assert [d.title for d in docs] == ["notes.md"]
    assert conn.skipped() == [SkippedFile(path="logo.png", reason="binary")]


async def test_files_source_including_everything_skips_binaries(tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text("hello")
    (tmp_path / "logo.png").write_bytes(PNG)
    conn = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="all",
            options={"path": str(tmp_path), "include": ["**/*"]},
            access=AccessConfig(public=True),
        )
    )
    assert [d.title async for d in conn.fetch()] == ["notes.md"]
    assert [s.path for s in conn.skipped()] == ["logo.png"]


async def test_detection_is_by_content_not_name(tmp_path: Path) -> None:
    files = {
        "notes.txt": b"\x7fELF\x02\x01\x01\x00\x00\x00binary",  # binary with a text name
        "Makefile": b"all:\n\techo hi\n",  # text without an extension
        "empty.md": b"",
        "latin1.txt": "café crème".encode("latin-1"),
        "stray-nul.md": b"# Title\n\nAlmost text\x00 but not quite.\n",
    }
    repo = _git_repo(tmp_path / "r", files)
    conn = git_conn(repo)
    docs = {d.title: d for d in [d async for d in conn.fetch()]}
    assert set(docs) == {"Makefile", "empty.md", "latin1.txt"}
    assert docs["latin1.txt"].content == "caf\ufffd cr\ufffdme"  # replaced, still indexed
    assert sorted((s.path, s.reason) for s in conn.skipped()) == [
        ("notes.txt", "binary"),
        ("stray-nul.md", "binary"),
    ]
    assert not any("\x00" in d.content for d in docs.values())  # FR-005


async def test_unchanged_binary_is_not_reported_again(tmp_path: Path) -> None:
    import os

    repo = _git_repo(tmp_path / "r", {"notes.md": b"text", "logo.png": PNG})
    first = git_conn(repo)
    _ = [d async for d in first.fetch()]
    again = git_conn(repo)
    assert [d async for d in again.fetch(since=first.cursor())] == []
    assert again.skipped() == []
    future = os.stat(repo / "logo.png").st_mtime + 10
    os.utime(repo / "logo.png", (future, future))  # touched: considered again
    third = git_conn(repo)
    _ = [d async for d in third.fetch(since=first.cursor())]
    assert [s.path for s in third.skipped()] == ["logo.png"]


async def test_sync_result_reports_skipped_files(tmp_path: Path) -> None:
    repo = _git_repo(
        tmp_path / "r", {"notes.md": b"text", "a.png": PNG, "b.zip": b"PK\x03\x04\x00"}
    )
    result = await ingest(git_conn(repo), TextChunker(), [InMemoryKeywordStore()])
    assert result.documents == 1
    assert result.skipped_count == 2
    assert sorted((s.path, s.reason) for s in result.skipped) == [
        ("a.png", "binary"),
        ("b.zip", "binary"),
    ]


async def test_sync_result_lists_at_most_50_skipped_files(tmp_path: Path) -> None:
    files = {f"img{i:02d}.png": PNG for i in range(60)} | {"notes.md": b"text"}
    result = await ingest(git_conn(_git_repo(tmp_path / "r", files)), TextChunker(), [])
    assert result.skipped_count == 60
    assert len(result.skipped) == 50


async def test_sync_result_with_nothing_skipped(docs_dir: Path) -> None:
    result = await ingest(files_conn(docs_dir, public=True), TextChunker(), [])
    assert (result.skipped_count, result.skipped) == (0, [])


async def test_each_skip_is_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    repo = _git_repo(tmp_path / "r", {"notes.md": b"text", "a.png": PNG, "b.png": PNG})
    caplog.set_level(logging.WARNING, logger="openrag.connectors.files")
    _ = [d async for d in git_conn(repo).fetch()]
    lines = [r.getMessage() for r in caplog.records if "skipped" in r.getMessage()]
    assert sorted(lines) == [
        "source repo: skipped a.png (binary)",
        "source repo: skipped b.png (binary)",
    ]


needs_non_root = pytest.mark.skipif(
    hasattr(__import__("os"), "geteuid") and __import__("os").geteuid() == 0,
    reason="root can read files without read permission",
)


@needs_non_root
async def test_unreadable_file_is_skipped_and_the_rest_indexed(tmp_path: Path) -> None:
    import os

    (tmp_path / "ok.md").write_text("readable")
    secret = tmp_path / "secret.md"
    secret.write_text("no permission")
    os.chmod(secret, 0)
    try:
        conn = files_conn(tmp_path, public=True)
        assert [d.title async for d in conn.fetch()] == ["ok.md"]
        assert [(s.path, s.reason) for s in conn.skipped()] == [("secret.md", "unreadable")]
    finally:
        os.chmod(secret, 0o644)


@needs_non_root
async def test_unreadable_file_is_retried_on_the_next_incremental_sync(tmp_path: Path) -> None:
    """Fixing permissions keeps the mtime, so an unreadable file mustn't advance the cursor."""
    import os

    (tmp_path / "ok.md").write_text("readable")
    secret = tmp_path / "secret.md"
    secret.write_text("now readable")
    os.chmod(secret, 0)
    first = files_conn(tmp_path, public=True)
    _ = [d async for d in first.fetch()]
    os.chmod(secret, 0o644)  # permissions fixed; mtime unchanged
    again = files_conn(tmp_path, public=True)
    assert [d.title async for d in again.fetch(since=first.cursor())] == ["secret.md"]


async def test_file_vanishing_mid_sync_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.md").write_text("stays")
    (tmp_path / "b.md").write_text("vanishes")
    conn = files_conn(tmp_path, public=True)
    real_open = Path.open

    def flaky_open(self: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        if self.name == "b.md":
            raise FileNotFoundError(2, "No such file or directory", str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", flaky_open)
    assert [d.title async for d in conn.fetch()] == ["a.md"]
    assert [(s.path, s.reason) for s in conn.skipped()] == [("b.md", "unreadable")]


async def test_file_deleted_after_listing_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.md").write_text("stays")
    conn = files_conn(tmp_path, public=True)
    listed = conn._paths() + [tmp_path / "gone.md"]  # listed, then deleted before stat
    monkeypatch.setattr(conn, "_paths", lambda: listed)
    assert [d.title async for d in conn.fetch()] == ["a.md"]
    assert [(s.path, s.reason) for s in conn.skipped()] == [("gone.md", "unreadable")]
    assert conn.cursor() is not None


async def test_git_source_whose_repository_is_missing_still_fails(tmp_path: Path) -> None:
    """Skipping is for single files; a missing repository still fails the sync (spec 004)."""
    from openrag.connectors.errors import SourceUnavailable

    with pytest.raises(SourceUnavailable, match="does not exist"):
        _ = [d async for d in git_conn(tmp_path / "no-such-repo").fetch()]


# --- Review of #29: retries and locked folders


def _set_mtime(path: Path, t: float) -> None:
    import os

    os.utime(path, (t, t))


@needs_non_root
async def test_older_unreadable_file_is_retried_after_newer_files(tmp_path: Path) -> None:
    """Tushar's case: old.md (older, unreadable) must not be skipped forever by new.md."""
    import os

    old, new = tmp_path / "old.md", tmp_path / "new.md"
    old.write_text("old content")
    new.write_text("new content")
    _set_mtime(old, 1000)
    _set_mtime(new, 2000)
    os.chmod(old, 0)
    try:
        first = files_conn(tmp_path, public=True)
        assert [d.title async for d in first.fetch()] == ["new.md"]
        assert [s.path for s in first.skipped()] == ["old.md"]

        still_locked = files_conn(tmp_path, public=True)
        assert [d.title async for d in still_locked.fetch(since=first.cursor())] == []
        assert [s.path for s in still_locked.skipped()] == ["old.md"]  # still reported

        os.chmod(old, 0o644)  # fixed; mtime unchanged
        fixed = files_conn(tmp_path, public=True)
        assert [d.title async for d in fixed.fetch(since=still_locked.cursor())] == ["old.md"]
        assert fixed.skipped() == []
        after = files_conn(tmp_path, public=True)
        assert [d async for d in after.fetch(since=fixed.cursor())] == []  # converged
    finally:
        os.chmod(old, 0o644)


@needs_non_root
@pytest.mark.parametrize("mode", [0o444, 0o000])
@pytest.mark.parametrize("kind", ["files", "git"])
async def test_locked_subfolder_is_reported_not_fatal(tmp_path: Path, mode: int, kind: str) -> None:
    """444: listable but not enterable; 000: not even listable. Neither fails the sync."""
    import os

    repo = tmp_path / "r"
    (repo / "locked").mkdir(parents=True)
    (repo / "ok.md").write_text("fine")
    (repo / "locked" / "inside.md").write_text("hidden")
    if kind == "git":
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    os.chmod(repo / "locked", mode)
    try:
        conn = git_conn(repo) if kind == "git" else files_conn(repo, public=True)
        docs = [d.title async for d in conn.fetch()]
        assert docs == ["ok.md"]
        skipped = [(s.path, s.reason) for s in conn.skipped()]
        assert any(p.startswith("locked") and r == "unreadable" for p, r in skipped), skipped

        os.chmod(repo / "locked", 0o755)  # fixed: picked up on the next incremental sync
        again = git_conn(repo) if kind == "git" else files_conn(repo, public=True)
        assert [d.title async for d in again.fetch(since=conn.cursor())] == ["locked/inside.md"]
    finally:
        os.chmod(repo / "locked", 0o755)


async def test_git_filename_that_is_not_utf8_does_not_fail_the_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openrag.connectors import git as git_module

    repo = _git_repo(tmp_path / "r", {"ok.md": b"fine"})
    real_run = subprocess.run

    def fake_run(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        if "ls-files" not in cmd:
            return real_run(cmd, *args, **kwargs)
        text = kwargs.pop("text", False)
        result = real_run(cmd, *args, **kwargs)
        result.stdout += b"caf\xe9.md\x00"  # a tracked name that isn't valid UTF-8
        if text:
            result.stdout = result.stdout.decode()  # what text=True does: raises
        return result

    monkeypatch.setattr(git_module.subprocess, "run", fake_run)
    conn = git_conn(repo)
    assert [d.title async for d in conn.fetch()] == ["ok.md"]


async def test_nul_far_into_a_large_file_is_still_detected(tmp_path: Path) -> None:
    big = tmp_path / "big.txt"
    big.write_bytes(b"a" * (2_500_000) + b"\x00" + b"b" * 10)
    (tmp_path / "ok.md").write_text("fine")
    conn = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(tmp_path), "include": ["**/*"]},
            access=AccessConfig(public=True),
        )
    )
    assert [d.title async for d in conn.fetch()] == ["ok.md"]
    assert [(s.path, s.reason) for s in conn.skipped()] == [("big.txt", "binary")]


@needs_non_root
async def test_listable_but_not_enterable_folder_without_is_file_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of #29 (Python 3.14): is_file() returns False instead of raising inside a
    0o444 folder, so the folder must be detected by its permissions, not by an error."""
    import os

    (tmp_path / "locked").mkdir()
    (tmp_path / "ok.md").write_text("fine")
    (tmp_path / "locked" / "inside.md").write_text("hidden")
    real_is_file = Path.is_file

    def quiet_is_file(self: Path, *args, **kwargs) -> bool:  # type: ignore[no-untyped-def]
        try:
            return real_is_file(self, *args, **kwargs)
        except OSError:
            return False  # what Python 3.14 does

    monkeypatch.setattr(Path, "is_file", quiet_is_file)
    os.chmod(tmp_path / "locked", 0o444)
    try:
        conn = files_conn(tmp_path, public=True)
        assert [d.title async for d in conn.fetch()] == ["ok.md"]
        assert [(s.path, s.reason) for s in conn.skipped()] == [("locked/", "unreadable")]
    finally:
        os.chmod(tmp_path / "locked", 0o755)


# --- Tushar's re-review of #29: locked folders outside the source, non-UTF-8 names


@needs_non_root
async def test_locked_folder_the_include_patterns_cannot_reach_is_not_reported(
    tmp_path: Path,
) -> None:
    """include: docs/**/*.md with a locked pgdata/ next to docs/: pgdata/ is not part of
    the source, so it isn't reported. A locked folder inside docs/ still is."""
    import os

    (tmp_path / "docs" / "private").mkdir(parents=True)
    (tmp_path / "pgdata").mkdir()
    (tmp_path / "docs" / "a.md").write_text("a")
    os.chmod(tmp_path / "pgdata", 0)
    os.chmod(tmp_path / "docs" / "private", 0)
    try:
        conn = build_connector(
            SourceConfig(
                type=SourceType.FILES,
                name="docs",
                options={"path": str(tmp_path), "include": ["docs/**/*.md"]},
                access=AccessConfig(public=True),
            )
        )
        assert [d.title async for d in conn.fetch()] == ["docs/a.md"]
        assert [(s.path, s.reason) for s in conn.skipped()] == [("docs/private/", "unreadable")]
    finally:
        os.chmod(tmp_path / "pgdata", 0o755)
        os.chmod(tmp_path / "docs" / "private", 0o755)


@needs_non_root
async def test_git_does_not_report_a_locked_folder_with_no_tracked_files(tmp_path: Path) -> None:
    import os

    repo = _git_repo(tmp_path / "r", {"ok.md": b"fine"})
    (repo / "scratch").mkdir()
    (repo / "scratch" / "notes.md").write_text("untracked")
    os.chmod(repo / "scratch", 0)
    try:
        conn = git_conn(repo)
        assert [d.title async for d in conn.fetch()] == ["ok.md"]
        assert conn.skipped() == []
    finally:
        os.chmod(repo / "scratch", 0o755)


@pytest.mark.parametrize(
    ("folder", "pattern", "covered"),
    [
        ("docs", "docs/**/*.md", True),
        ("docs/private", "docs/**/*.md", True),
        ("pgdata", "docs/**/*.md", False),
        ("anything/deep", "**/*.md", True),
        ("src", "*.md", False),  # top-level files only
        ("src", "src/*.py", True),
        ("src/pkg", "src/*.py", False),
        ("Docs", "docs/*.md", True),  # case: err on the side of reporting
        ("a", "a", False),  # the pattern names the folder itself, not its contents
        ("v1", "v[0-9]/*.md", True),
    ],
)
def test_folder_covered_by_pattern(folder: str, pattern: str, covered: bool) -> None:
    from openrag.connectors.files import _could_contain

    assert _could_contain(tuple(folder.split("/")), pattern) is covered


async def test_locked_folder_whose_name_is_not_utf8_is_reported_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tushar: such a folder made the sync response fail to serialise (500). macOS can't
    create one, so os.walk and os.access are simulated."""
    import os

    from openrag.connectors import files as files_module
    from openrag.core.models import SkippedFile

    (tmp_path / "ok.md").write_text("fine")
    bad = "caf\udce9"  # what os.fsdecode gives for b"caf\xe9"
    real_walk, real_access = os.walk, os.access

    def fake_walk(top, *args, **kwargs):  # type: ignore[no-untyped-def]
        for dirpath, dirnames, filenames in real_walk(top, *args, **kwargs):
            if Path(dirpath) == tmp_path:
                dirnames.append(bad)
            yield dirpath, dirnames, filenames

    def fake_access(path, mode, *args, **kwargs):  # type: ignore[no-untyped-def]
        if Path(path).name == bad:
            return False
        return real_access(path, mode, *args, **kwargs)

    monkeypatch.setattr(files_module.os, "walk", fake_walk)
    monkeypatch.setattr(files_module.os, "access", fake_access)
    conn = files_conn(tmp_path, public=True)
    assert [d.title async for d in conn.fetch()] == ["ok.md"]
    assert [(s.path, s.reason) for s in conn.skipped()] == [("caf\ufffd/", "unreadable")]
    for s in conn.skipped():
        SkippedFile.model_validate_json(s.model_dump_json())  # serialisable


# --- ADR 0015: one listing, then reconcile (spec 010/#6, spec 011/#9) ----------------------


async def test_binary_file_loses_its_text_when_access_is_narrowed(tmp_path: Path) -> None:
    """Principle I: an old copy must not stay public after the source is restricted,
    even when the file can no longer be read (review of #40, item 1)."""
    from openrag.core.models import Principal

    folder = tmp_path / "docs"
    folder.mkdir()
    note = folder / "policy.md"
    note.write_text("# Policy\n\nlunch menu and public text")
    stores = [InMemoryKeywordStore()]  # type: ignore[list-item]
    public = files_conn(folder, public=True)
    first = await ingest(public, TextChunker(), stores)
    assert first.documents == 1
    hits = await stores[0].search("lunch menu", Principal(user_id="bob"), 10)
    assert any("lunch menu" in h.chunk.content for h in hits)  # type: ignore[union-attr]

    # the file becomes binary, and the source is restricted to hr
    note.write_bytes(b"\x00\x01binary now")
    restricted = files_conn(folder, groups={"hr"})
    second = await ingest(restricted, TextChunker(), stores, since=public.cursor())
    assert second.deleted == 1
    assert await stores[0].search("lunch menu", Principal(user_id="bob"), 10) == []


async def test_unreadable_file_keeps_its_chunks_when_access_is_unchanged(tmp_path: Path) -> None:
    """A transient permission problem is not a deletion (ADR 0015)."""
    folder = tmp_path / "docs"
    folder.mkdir()
    note = folder / "notes.md"
    note.write_text("# Notes\n\nreconcile rule text")
    stores = [InMemoryKeywordStore()]  # type: ignore[list-item]
    conn = files_conn(folder, public=True)
    await ingest(conn, TextChunker(), stores)
    note.chmod(0)
    try:
        again = files_conn(folder, public=True)
        result = await ingest(again, TextChunker(), stores, since=conn.cursor())
        assert result.deleted == 0
        assert "docs:notes.md" in await stores[0].document_ids(prefix="docs:")
    finally:
        note.chmod(0o644)


async def test_rename_keeps_the_content_even_with_a_cursor(tmp_path: Path) -> None:
    """A rename keeps mtime, so fetch() skips it; the listing still finds it (item 2)."""
    folder = tmp_path / "docs"
    folder.mkdir()
    old = folder / "a.md"
    old.write_text("# A\n\nrenamed content stays searchable")
    stores = [InMemoryKeywordStore()]  # type: ignore[list-item]
    conn = files_conn(folder, public=True)
    await ingest(conn, TextChunker(), stores)
    old.rename(folder / "b.md")
    second = await ingest(
        files_conn(folder, public=True), TextChunker(), stores, since=conn.cursor()
    )
    assert second.deleted == 1
    assert second.documents == 1
    held = await stores[0].document_ids(prefix="docs:")
    assert held == {"docs:b.md"}


async def test_locked_folder_is_not_treated_as_deleted(tmp_path: Path) -> None:
    """A folder that cannot be listed is unknown: keep what is under it (item 3)."""
    folder = tmp_path / "docs"
    locked = folder / "secret"
    locked.mkdir(parents=True)
    (folder / "open.md").write_text("# Open\n\nopen text")
    (locked / "inside.md").write_text("# Inside\n\nlocked text")
    stores = [InMemoryKeywordStore()]  # type: ignore[list-item]
    conn = files_conn(folder, public=True)
    await ingest(conn, TextChunker(), stores)
    locked.chmod(0)
    try:
        second = await ingest(
            files_conn(folder, public=True), TextChunker(), stores, since=conn.cursor()
        )
        assert second.deleted == 0
        assert "docs:secret/inside.md" in await stores[0].document_ids(prefix="docs:")
    finally:
        locked.chmod(0o755)


# --- Spec 011 (#9, first slice): PDFs through the sync contract (ADR 0015) -----------------


def _pdf_source(folder: Path, include: list[str] | None = None):  # type: ignore[no-untyped-def]
    options: dict[str, object] = {"path": str(folder)}
    if include is not None:
        options["include"] = include
    return build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options=options,
            access=AccessConfig(public=True),  # type: ignore[arg-type]
        )
    )


async def test_pdf_in_a_files_source_is_indexed_as_text(tmp_path: Path) -> None:
    from conftest import make_pdf

    (tmp_path / "doc.pdf").write_bytes(make_pdf(["PDF retry policy exponential backoff"]))
    (tmp_path / "notes.md").write_text("markdown notes")
    conn = _pdf_source(tmp_path, include=["**/*.pdf", "**/*.md"])
    docs = [d async for d in conn.fetch()]
    by_title = {d.title: d for d in docs}
    assert set(by_title) == {"doc.pdf", "notes.md"}
    pdf = by_title["doc.pdf"]
    assert "PDF retry policy exponential backoff" in pdf.content
    assert pdf.mime_type == "application/pdf"


async def test_pdf_with_no_text_is_not_indexed(tmp_path: Path) -> None:
    from conftest import make_pdf

    from openrag.indexing import InMemoryKeywordStore
    from openrag.worker.pipeline import ingest

    (tmp_path / "scan.pdf").write_bytes(make_pdf([""]))
    (tmp_path / "notes.md").write_text("kept markdown")
    conn = _pdf_source(tmp_path, include=["**/*.pdf", "**/*.md"])
    result = await ingest(conn, TextChunker(), [InMemoryKeywordStore()])  # type: ignore[list-item]
    assert result.documents == 1
    assert [d.title for d in [dd async for dd in conn.read(["scan.pdf", "notes.md"])]] == [
        "notes.md"
    ]


async def test_a_pdf_without_the_pdf_extra_fails_before_anything_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of #41, item 2: the extra is checked at listing time, before a.md is written."""
    import sys

    from conftest import make_pdf

    from openrag.indexing import InMemoryKeywordStore
    from openrag.parsers.pdf import PdfParserUnavailable
    from openrag.worker.pipeline import ingest

    (tmp_path / "a.md").write_text("markdown text")
    (tmp_path / "b.pdf").write_bytes(make_pdf(["needs the extra"]))
    for name in [m for m in sys.modules if m == "pypdf" or m.startswith("pypdf.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "pypdf", None)
    monkeypatch.setattr(
        "openrag.connectors.files.FilesConnector._pdf_available", staticmethod(lambda: False)
    )
    store = InMemoryKeywordStore()
    conn = _pdf_source(tmp_path, include=["**/*.pdf", "**/*.md"])
    with pytest.raises(PdfParserUnavailable, match="openrag\\[pdf\\]"):
        await ingest(conn, TextChunker(), [store])  # type: ignore[list-item]
    assert await store.document_ids(prefix="docs:") == set()  # nothing was written


async def test_pdf_that_became_a_scan_loses_its_old_chunks_when_access_narrows(
    tmp_path: Path,
) -> None:
    """Review of #41, item 1: a skipped PDF must not keep old text under an old ACL."""
    from conftest import make_pdf

    from openrag.core.models import Principal
    from openrag.indexing import InMemoryKeywordStore
    from openrag.worker.pipeline import ingest

    folder = tmp_path / "docs"
    folder.mkdir()
    pdf = folder / "policy.pdf"
    pdf.write_bytes(make_pdf(["lunch menu public text"]))
    stores = [InMemoryKeywordStore()]  # type: ignore[list-item]
    public = _pdf_source(folder, include=["**/*.pdf"])
    first = await ingest(public, TextChunker(), stores)
    assert first.documents == 1
    assert any(
        "lunch menu" in h.chunk.content
        for h in await stores[0].search("lunch menu", Principal(user_id="bob"), 10)  # type: ignore[union-attr]
    )

    pdf.write_bytes(make_pdf([""]))  # now a scan
    restricted = build_connector(
        SourceConfig(
            type=SourceType.FILES,
            name="docs",
            options={"path": str(folder), "include": ["**/*.pdf"]},
            access=AccessConfig(groups={"hr"}),
        )
    )
    await ingest(restricted, TextChunker(), stores, since=public.cursor())
    assert await stores[0].search("lunch menu", Principal(user_id="bob"), 10) == []
