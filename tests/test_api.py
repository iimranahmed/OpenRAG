from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from openrag.api.app import create_app
from openrag.core.config import AccessConfig, OpenRAGConfig, SourceConfig
from openrag.core.models import SourceType


def client(docs_dir: Path) -> TestClient:
    cfg = OpenRAGConfig(
        sources=[
            SourceConfig(
                type=SourceType.FILES,
                name="docs",
                options={"path": str(docs_dir)},
                access=AccessConfig(public=True),
            ),
            SourceConfig(type=SourceType.JIRA, name="jira"),
        ]
    )
    return TestClient(create_app(cfg))


def test_health(docs_dir: Path) -> None:
    assert client(docs_dir).get("/v1/health").json()["status"] == "ok"


def test_sync_then_search(docs_dir: Path) -> None:
    c = client(docs_dir)
    assert c.post("/v1/sources/docs/sync").json()["documents"] == 2
    hits = c.post("/v1/search", json={"query": "exponential backoff"}).json()
    assert hits[0]["chunk"]["metadata"]["breadcrumb"] == "payments.md › Payments › Retry policy"


def test_unknown_and_unimplemented(docs_dir: Path) -> None:
    c = client(docs_dir)
    assert c.post("/v1/sources/nope/sync").status_code == 404
    assert c.post("/v1/sources/jira/sync").status_code == 501
    # Nothing synced yet: nothing to answer from, so no model is needed (spec 003 FR-007).
    assert c.post("/v1/query", json={"question": "hi"}).status_code == 200


def test_restricted_source_through_the_api(two_sources: tuple[Path, Path]) -> None:
    restricted, _ = two_sources
    cfg = OpenRAGConfig(
        sources=[
            SourceConfig(
                type=SourceType.FILES,
                name="ledger",
                options={"path": str(restricted)},
                access=AccessConfig(groups={"eng"}),
            )
        ]
    )
    with TestClient(create_app(cfg)) as c:
        assert c.post("/v1/sources/ledger/sync").json()["documents"] == 1
        query = {"query": "ledger reconciliation"}
        member = {"X-OpenRAG-User": "alice", "X-OpenRAG-Groups": "eng"}
        assert c.post("/v1/search", json=query, headers=member).json()
        assert c.post("/v1/search", json=query, headers={"X-OpenRAG-User": "bob"}).json() == []
        assert c.post("/v1/search", json=query).json() == []  # no identity headers


def test_app_refuses_to_start_with_an_unprotected_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic import ValidationError

    cfg_file = tmp_path / "openrag.yaml"
    cfg_file.write_text(
        f"sources:\n  - {{type: git, name: secret-repo, options: {{path: {tmp_path}}}}}\n"
    )
    monkeypatch.setenv("OPENRAG_CONFIG", str(cfg_file))
    with pytest.raises(ValidationError, match="secret-repo"):
        create_app()


@pytest.mark.parametrize(
    ("before", "after", "bob_sees_it"),
    [
        ({"public": True}, {"groups": {"payments"}}, False),
        ({"groups": {"payments"}}, {"public": True}, True),
    ],
)
def test_access_change_applies_to_unchanged_files(
    two_sources: tuple[Path, Path],
    before: dict[str, object],
    after: dict[str, object],
    bob_sees_it: bool,
) -> None:
    """US3: restart with new access, carry the old cursor over (as #5 will), sync, no file edits."""
    restricted, _ = two_sources

    def app_with(access: dict[str, object]) -> TestClient:
        src = SourceConfig(
            type=SourceType.FILES,
            name="ledger",
            options={"path": str(restricted)},
            access=AccessConfig(**access),  # type: ignore[arg-type]
        )
        return TestClient(create_app(OpenRAGConfig(sources=[src])))

    query = {"query": "ledger reconciliation"}
    member = {"X-OpenRAG-User": "carol", "X-OpenRAG-Groups": "payments"}
    bob = {"X-OpenRAG-User": "bob"}
    with app_with(before) as first:
        cursor = first.post("/v1/sources/ledger/sync").json()["cursor"]
    with app_with(after) as second:  # in-memory stores start empty: re-ingest is required anyway
        from openrag.core.interfaces import SyncState
        from openrag.worker.pipeline import source_settings

        # Stored with the *new* settings, so the API passes the old cursor on: this
        # checks the connector's own access check, behind the settings check (#36).
        src = second.app.state.config.sources[0]  # type: ignore[attr-defined]
        states = second.app.state.sync_state  # type: ignore[attr-defined]

        async def seed() -> None:
            async with states.lock("ledger") as lease:
                await lease.save(
                    SyncState(source="ledger", cursor=cursor, settings=source_settings(src))
                )

        second.portal.call(seed)  # type: ignore[union-attr]
        assert second.post("/v1/sources/ledger/sync").json()["documents"] == 1
        assert second.post("/v1/search", json=query, headers=member).json()
        assert bool(second.post("/v1/search", json=query, headers=bob).json()) is bob_sees_it


# --- Spec 004 US3 (#28): sync reports whole-source problems as 409


def test_sync_of_missing_source_folders_is_409(tmp_path: Path) -> None:
    srcs = [
        SourceConfig(
            type=t,
            name=n,
            options={"path": str(tmp_path / "nowhere")},
            access=AccessConfig(public=True),
        )
        for t, n in ((SourceType.FILES, "docs"), (SourceType.GIT, "repo"))
    ]
    with TestClient(create_app(OpenRAGConfig(sources=srcs))) as c:
        for name in ("docs", "repo"):
            r = c.post(f"/v1/sources/{name}/sync")
            assert r.status_code == 409
            detail = r.json()["detail"]
            assert f"Source '{name}'" in detail and "nowhere" in detail
            assert "Traceback" not in r.text


def test_failed_resync_keeps_the_cursor(tmp_path: Path) -> None:
    import shutil

    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text("# A\n\nalpha")
    src = SourceConfig(
        type=SourceType.FILES,
        name="docs",
        options={"path": str(folder)},
        access=AccessConfig(public=True),
    )
    with TestClient(create_app(OpenRAGConfig(sources=[src]))) as c:
        first = c.post("/v1/sources/docs/sync").json()["cursor"]
        shutil.rmtree(folder)
        assert c.post("/v1/sources/docs/sync").status_code == 409
        [info] = c.get("/v1/sources").json()
        assert info["cursor"] == first


def test_sync_response_lists_skipped_files(tmp_path: Path) -> None:
    (tmp_path / "notes.md").write_text("hello")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    src = SourceConfig(
        type=SourceType.FILES,
        name="all",
        options={"path": str(tmp_path), "include": ["**/*"]},
        access=AccessConfig(public=True),
    )
    with TestClient(create_app(OpenRAGConfig(sources=[src]))) as c:
        body = c.post("/v1/sources/all/sync").json()
    assert body["documents"] == 1
    assert body["skipped_count"] == 1
    assert body["skipped"] == [{"path": "logo.png", "reason": "binary"}]


def query_app(docs_dir: Path, llm: object) -> TestClient:
    src = SourceConfig(
        type=SourceType.FILES,
        name="docs",
        options={"path": str(docs_dir)},
        access=AccessConfig(public=True),
    )
    return TestClient(create_app(OpenRAGConfig(sources=[src]), llm=llm))  # type: ignore[arg-type]


def test_query_returns_a_cited_answer(docs_dir: Path) -> None:
    from conftest import FakeLLM

    with query_app(docs_dir, FakeLLM("Exponential backoff [1].")) as c:
        c.post("/v1/sources/docs/sync")
        r = c.post("/v1/query", json={"question": "What is the retry policy for gateway timeouts?"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == "Exponential backoff [1]."
    assert body["citations"][0]["id"] == 1
    assert body["citations"][0]["document_id"] == "docs:payments.md"
    assert set(body["citations"][0]) == {"id", "document_id", "title", "source", "url"}
    assert isinstance(body["latency_ms"], int)


@pytest.mark.parametrize("question", ["", "   ", "x" * 2001])
def test_query_rejects_bad_questions(docs_dir: Path, question: str) -> None:
    from conftest import FakeLLM

    with query_app(docs_dir, FakeLLM()) as c:
        assert c.post("/v1/query", json={"question": question}).status_code == 422


def test_query_with_unknown_source_is_rejected(docs_dir: Path) -> None:
    from conftest import FakeLLM

    llm = FakeLLM("x [1].")
    with query_app(docs_dir, llm) as c:
        r = c.post(
            "/v1/query", json={"question": "retry policy", "sources": ["docs", "nope", "jira"]}
        )
    assert r.status_code == 400
    assert "nope" in r.json()["detail"] and "jira" in r.json()["detail"]
    assert llm.calls == []


@pytest.mark.parametrize(
    ("error_name", "status"),
    [
        ("not_configured", 503),
        ("busy", 503),
        ("failed", 502),
        ("timeout", 504),
        ("refused", 422),
    ],
)
def test_query_maps_model_errors(docs_dir: Path, error_name: str, status: int) -> None:
    from conftest import FakeLLM

    from openrag.generation.errors import LLMNotConfigured, LLMRefused, LLMTimeout, LLMUnavailable

    error = {
        "not_configured": LLMNotConfigured("Language model not configured: set ANTHROPIC_API_KEY"),
        "busy": LLMUnavailable("The language model provider is busy", busy=True),
        "failed": LLMUnavailable("The language model provider failed"),
        "timeout": LLMTimeout("The language model did not respond in time"),
        "refused": LLMRefused("The language model declined to answer this question."),
    }[error_name]
    with query_app(docs_dir, FakeLLM(error=error)) as c:
        c.post("/v1/sources/docs/sync")
        r = c.post("/v1/query", json={"question": "What is the retry policy for gateway timeouts?"})
    assert r.status_code == status
    assert r.json() == {"detail": str(error)}  # no partial answer


def test_app_without_credentials_still_serves_search_and_sync(
    docs_dir: Path, no_llm_credentials: None
) -> None:
    src = SourceConfig(
        type=SourceType.FILES,
        name="docs",
        options={"path": str(docs_dir)},
        access=AccessConfig(public=True),
    )
    with TestClient(create_app(OpenRAGConfig(sources=[src]))) as c:  # default: Anthropic
        assert c.get("/v1/health").status_code == 200
        assert c.post("/v1/sources/docs/sync").status_code == 200
        assert c.post("/v1/search", json={"query": "retry policy"}).json()
        r = c.post("/v1/query", json={"question": "What is the retry policy for gateway timeouts?"})
    assert r.status_code == 503
    assert "ANTHROPIC_API_KEY" in r.json()["detail"]


def test_streaming_is_rejected_for_now(docs_dir: Path) -> None:
    from conftest import FakeLLM

    llm = FakeLLM("Exponential backoff [1].")
    with query_app(docs_dir, llm) as c:
        c.post("/v1/sources/docs/sync")
        q = "What is the retry policy for gateway timeouts?"
        r = c.post("/v1/query", json={"question": q, "stream": True})
        assert r.status_code == 400
        assert "not supported yet" in r.json()["detail"] and "#30" in r.json()["detail"]
        assert llm.calls == []
        assert c.post("/v1/query", json={"question": q}).status_code == 200


def test_incomplete_answer_is_an_error_not_a_200(docs_dir: Path) -> None:
    from conftest import FakeLLM

    from openrag.generation.errors import LLMIncomplete

    err = LLMIncomplete("The answer was cut off; raise llm.max_tokens")
    with query_app(docs_dir, FakeLLM(error=err)) as c:
        c.post("/v1/sources/docs/sync")
        r = c.post("/v1/query", json={"question": "What is the retry policy for gateway timeouts?"})
    assert r.status_code == 502 and r.json() == {"detail": str(err)}


def test_query_without_the_anthropic_sdk_is_503(
    docs_dir: Path, no_llm_credentials: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "anthropic", None)
    src = SourceConfig(
        type=SourceType.FILES,
        name="docs",
        options={"path": str(docs_dir)},
        access=AccessConfig(public=True),
    )
    with TestClient(create_app(OpenRAGConfig(sources=[src]))) as c:
        c.post("/v1/sources/docs/sync")
        r = c.post("/v1/query", json={"question": "What is the retry policy for gateway timeouts?"})
    assert r.status_code == 503 and "openrag[anthropic]" in r.json()["detail"]


# --- Spec 013: GET /v1/documents/{id} ---------------------------------------------------


def _doc_source(folder: Path, name: str = "docs", **access: object) -> SourceConfig:
    return SourceConfig(
        type=SourceType.FILES,
        name=name,
        options={"path": str(folder)},
        access=AccessConfig(**access),  # type: ignore[arg-type]
    )


def test_get_document_returns_chunks_in_order(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    (folder / "guide").mkdir(parents=True)
    (folder / "guide" / "setup.md").write_text(
        "# Setup\n\nfirst paragraph text\n\n## Next\n\nsecond paragraph text\n"
    )
    with TestClient(create_app(OpenRAGConfig(sources=[_doc_source(folder, public=True)]))) as c:
        assert c.post("/v1/sources/docs/sync").status_code == 200
        r = c.get("/v1/documents/docs:guide/setup.md")
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "docs:guide/setup.md"
        positions = [chunk["position"] for chunk in body["chunks"]]
        assert positions == sorted(positions) and len(positions) >= 2
        # vectors are never returned to callers (review of #43)
        assert all(chunk["embedding"] is None for chunk in body["chunks"])


def test_get_document_unknown_id_is_404(tmp_path: Path) -> None:
    with TestClient(create_app(OpenRAGConfig())) as c:
        assert c.get("/v1/documents/docs:nope.md").status_code == 404


def test_get_document_hidden_is_404_like_unknown(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "ledger.md").write_text("# Ledger\n\nsecret ledger text")
    src = _doc_source(folder, groups=["payments"])
    with TestClient(create_app(OpenRAGConfig(sources=[src]))) as c:
        assert c.post("/v1/sources/docs/sync").status_code == 200
        outsider = c.get("/v1/documents/docs:ledger.md", headers={"X-OpenRAG-User": "bob"})
        unknown = c.get("/v1/documents/docs:other.md", headers={"X-OpenRAG-User": "bob"})
        anonymous = c.get("/v1/documents/docs:ledger.md")
        assert outsider.status_code == 404
        assert outsider.json() == unknown.json()  # no existence leak
        assert anonymous.status_code == 404
        member = c.get(
            "/v1/documents/docs:ledger.md",
            headers={"X-OpenRAG-User": "carol", "X-OpenRAG-Groups": "payments"},
        )
        assert member.status_code == 200
        assert "secret ledger text" in member.json()["chunks"][0]["content"]


def test_get_document_accepts_url_encoded_id(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "notes.md").write_text("# Notes\n\nhello notes")
    with TestClient(create_app(OpenRAGConfig(sources=[_doc_source(folder, public=True)]))) as c:
        c.post("/v1/sources/docs/sync")
        assert c.get("/v1/documents/docs%3Anotes.md").status_code == 200
        assert c.get("/v1/documents/docs:notes.md").status_code == 200


# -- Spec 006: sync state survives restarts -------------------------------------------

import os  # noqa: E402
import uuid  # noqa: E402
from collections.abc import Iterator  # noqa: E402

from openrag.core.config import StoreConfig  # noqa: E402

PG_URL = os.environ.get("OPENRAG_TEST_PG_URL")
needs_pg = [
    pytest.mark.integration,
    pytest.mark.skipif(not PG_URL, reason="OPENRAG_TEST_PG_URL not set"),
]


@pytest.fixture
def pg_table() -> Iterator[str]:
    """A fresh chunk table name; the table and its sync state are dropped afterwards."""
    import psycopg
    from psycopg import sql

    table = f"test_api_{uuid.uuid4().hex[:8]}"
    yield table
    if not PG_URL:
        return
    with psycopg.connect(PG_URL, autocommit=True) as conn:
        conn.execute(
            sql.SQL("DROP TABLE IF EXISTS {}, {}").format(
                sql.Identifier(table), sql.Identifier(f"{table}_sync_state")
            )
        )


def pg_app(
    table: str, sources: list[SourceConfig], keyword: str = "postgres", **kw: object
) -> TestClient:
    assert PG_URL
    cfg = OpenRAGConfig(
        sources=sources,
        vector_store=StoreConfig(type="pgvector", url=PG_URL, table=table),
        keyword_store=StoreConfig(type=keyword),
    )
    return TestClient(create_app(cfg), **kw)  # type: ignore[arg-type]


def files_source(path: Path, name: str = "docs", **access: object) -> SourceConfig:
    return SourceConfig(
        type=SourceType.FILES,
        name=name,
        options={"path": str(path)},
        access=AccessConfig(**(access or {"public": True})),  # type: ignore[arg-type]
    )


def touch_later(path: Path) -> None:
    st = path.stat()
    os.utime(path, (st.st_atime + 10, st.st_mtime + 10))


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_restart_continues_from_the_last_sync(docs_dir: Path, pg_table: str, _: int) -> None:
    """US1: no full re-sync after a restart; full=true still re-reads everything."""
    with pg_app(pg_table, [files_source(docs_dir)]) as first:
        everything = first.post("/v1/sources/docs/sync").json()["documents"]
        assert everything >= 2
    with pg_app(pg_table, [files_source(docs_dir)]) as second:  # restart
        assert second.post("/v1/sources/docs/sync").json()["documents"] == 0
        touch_later(docs_dir / "payments.md")
        assert second.post("/v1/sources/docs/sync").json()["documents"] == 1
        assert second.post("/v1/sources/docs/sync?full=true").json()["documents"] == everything
    # A renamed source is a new source: full sync (spec edge case).
    with pg_app(pg_table, [files_source(docs_dir, name="handbook")]) as renamed:
        assert renamed.post("/v1/sources/handbook/sync").json()["documents"] == everything


@pytest.mark.parametrize("backend", ["memory", pytest.param("pgvector", marks=needs_pg)])
def test_failed_sync_keeps_the_stored_state(
    docs_dir: Path, pg_table: str, backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """US1 / FR-002."""
    sources = [files_source(docs_dir)]
    c = (
        pg_app(pg_table, sources, raise_server_exceptions=False)
        if backend == "pgvector"
        else TestClient(create_app(OpenRAGConfig(sources=sources)), raise_server_exceptions=False)
    )
    with c:
        c.post("/v1/sources/docs/sync")
        before = c.get("/v1/sources").json()

        async def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("embedding service down")

        monkeypatch.setattr("openrag.api.app.ingest", boom)
        touch_later(docs_dir / "payments.md")
        assert c.post("/v1/sources/docs/sync").status_code == 500
        assert c.get("/v1/sources").json() == before
        monkeypatch.undo()
        assert c.post("/v1/sources/docs/sync").json()["documents"] == 1  # retried, not lost


@pytest.mark.parametrize(
    ("before", "after", "bob_sees_it"),
    [
        pytest.param({"public": True}, {"groups": {"payments"}}, False, marks=needs_pg),
        pytest.param({"groups": {"payments"}}, {"public": True}, True, marks=needs_pg),
    ],
)
def test_access_change_after_restart_applies_to_unchanged_files(
    two_sources: tuple[Path, Path],
    pg_table: str,
    before: dict[str, object],
    after: dict[str, object],
    bob_sees_it: bool,
) -> None:
    """US1, Principle I: the stored position must not let old access rules survive."""
    restricted, _ = two_sources
    query = {"query": "ledger reconciliation"}
    member = {"X-OpenRAG-User": "carol", "X-OpenRAG-Groups": "payments"}
    with pg_app(pg_table, [files_source(restricted, name="ledger", **before)]) as first:
        assert first.post("/v1/sources/ledger/sync").json()["documents"] == 1
    with pg_app(pg_table, [files_source(restricted, name="ledger", **after)]) as second:
        assert second.post("/v1/sources/ledger/sync").json()["documents"] == 1
        assert second.post("/v1/search", json=query, headers=member).json()
        bob = second.post("/v1/search", json=query, headers={"X-OpenRAG-User": "bob"}).json()
        assert bool(bob) is bob_sees_it


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_in_memory_keyword_store_means_a_full_sync_after_restart(
    docs_dir: Path, pg_table: str, _: int
) -> None:
    """Research R3: the in-memory keyword index is empty after a restart, so sync fully."""
    with pg_app(pg_table, [files_source(docs_dir)], keyword="memory") as first:
        everything = first.post("/v1/sources/docs/sync").json()["documents"]
    with pg_app(pg_table, [files_source(docs_dir)], keyword="memory") as second:
        assert second.post("/v1/sources/docs/sync").json()["documents"] == everything


@pytest.mark.parametrize("backend", ["memory", pytest.param("pgvector", marks=needs_pg)])
def test_sources_show_the_last_sync(docs_dir: Path, pg_table: str, backend: str) -> None:
    """US2: time and counts of the last successful sync; null when never synced."""
    from datetime import datetime

    def app(sources: list[SourceConfig]) -> TestClient:
        if backend == "pgvector":
            return pg_app(pg_table, sources)
        return TestClient(create_app(OpenRAGConfig(sources=sources)))

    sources = [files_source(docs_dir), files_source(docs_dir, name="later")]
    with app(sources) as c:
        listed = {s["name"]: s for s in c.get("/v1/sources").json()}
        assert listed["docs"]["last_sync"] is None and listed["later"]["last_sync"] is None
        result = c.post("/v1/sources/docs/sync").json()
        docs = next(s for s in c.get("/v1/sources").json() if s["name"] == "docs")
        last = docs["last_sync"]
        assert (last["documents"], last["chunks"], last["skipped"]) == (
            result["documents"],
            result["chunks"],
            result.get("skipped_count", 0),
        )
        assert datetime.fromisoformat(last["at"]).tzinfo is not None
        assert docs["cursor"] == result["cursor"]
    if backend == "pgvector":
        with app(sources[:1]) as restarted:  # "later" removed from the config: not listed
            listed = restarted.get("/v1/sources").json()
            assert [s["name"] for s in listed] == ["docs"]
            assert listed[0]["last_sync"] == last


def drop_chunk_table(table: str) -> None:
    import psycopg
    from psycopg import sql

    assert PG_URL
    with psycopg.connect(PG_URL, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier(table)))


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_rebuilt_index_is_fully_synced(docs_dir: Path, pg_table: str, _: int) -> None:
    """US3 / SC-002: drop the table (ADR 0005's fix), restart, sync: nothing is skipped."""
    with pg_app(pg_table, [files_source(docs_dir)]) as first:
        everything = first.post("/v1/sources/docs/sync").json()["documents"]
    drop_chunk_table(pg_table)
    with pg_app(pg_table, [files_source(docs_dir)]) as rebuilt:
        assert rebuilt.get("/v1/sources").json()[0]["last_sync"] is None
        assert rebuilt.post("/v1/sources/docs/sync").json()["documents"] == everything
        assert rebuilt.post("/v1/search", json={"query": "exponential backoff"}).json()


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_one_sync_per_source_across_instances(
    docs_dir: Path, tmp_path: Path, pg_table: str, monkeypatch: pytest.MonkeyPatch, _: int
) -> None:
    """US3 / FR-005 / SC-003: two instances, same source at once → one 423; others run."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor

    import openrag.api.app as api

    real_ingest = api.ingest

    async def slow_ingest(*args: object, **kwargs: object) -> object:
        await asyncio.sleep(0.5)  # keeps the lock held long enough to overlap
        return await real_ingest(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(api, "ingest", slow_ingest)
    other = tmp_path / "other"
    other.mkdir()
    (other / "note.md").write_text("another source")
    sources = [files_source(docs_dir), files_source(other, name="other")]
    with pg_app(pg_table, sources) as a, pg_app(pg_table, sources) as b:
        with ThreadPoolExecutor(3) as pool:
            jobs = [
                pool.submit(a.post, "/v1/sources/docs/sync"),
                pool.submit(b.post, "/v1/sources/docs/sync"),
                pool.submit(b.post, "/v1/sources/other/sync"),
            ]
            first, second, parallel = (j.result() for j in jobs)
        codes = sorted([first.status_code, second.status_code])
        assert codes == [200, 423], (first.text, second.text)
        refused = first if first.status_code == 423 else second
        assert "already in progress" in refused.json()["detail"]
        assert parallel.status_code == 200  # a different source isn't blocked
        winner = first if first.status_code == 200 else second
        stored = {s["name"]: s for s in a.get("/v1/sources").json()}
        assert stored["docs"]["cursor"] == winner.json()["cursor"]
        assert b.post("/v1/sources/docs/sync").status_code == 200  # lock released


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_instances_share_the_stored_position(docs_dir: Path, pg_table: str, _: int) -> None:
    """US3: what instance A stored is what instance B lists and continues from."""
    with (
        pg_app(pg_table, [files_source(docs_dir)]) as a,
        pg_app(pg_table, [files_source(docs_dir)]) as b,
    ):
        result = a.post("/v1/sources/docs/sync").json()
        listed = b.get("/v1/sources").json()[0]
        assert listed["cursor"] == result["cursor"]
        assert listed["last_sync"]["documents"] == result["documents"]
        assert b.post("/v1/sources/docs/sync").json()["documents"] == 0


# --- Review of #36: settings changes, lost locks, rebuilt indexes, future-dated files


def old_file(path: Path, text: str) -> None:
    """A file older than any cursor, like one that was there all along."""
    path.write_text(text)
    os.utime(path, (1_000_000, 1_000_000))


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_include_change_after_restart_indexes_newly_covered_files(
    docs_dir: Path, pg_table: str, _: int
) -> None:
    """Item 1: adding a pattern must pick up files older than the stored cursor."""
    old_file(docs_dir / "tool.py", "def zephyr_quill(): pass")
    md_only = files_source(docs_dir)
    md_only.options["include"] = ["**/*.md"]
    with pg_app(pg_table, [md_only]) as first:
        markdown = first.post("/v1/sources/docs/sync").json()["documents"]
    with_py = files_source(docs_dir)
    with_py.options["include"] = ["**/*.md", "**/*.py"]
    with pg_app(pg_table, [with_py]) as second:  # restart with the new setting
        # A full sync: the Markdown files again, plus tool.py (older than the cursor).
        assert second.post("/v1/sources/docs/sync").json()["documents"] == markdown + 1
        assert second.post("/v1/search", json={"query": "zephyr_quill"}).json()
        assert second.post("/v1/sources/docs/sync").json()["documents"] == 0  # then incremental


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_path_change_after_restart_indexes_the_new_folder(
    docs_dir: Path, tmp_path: Path, pg_table: str, _: int
) -> None:
    """Item 1: pointing a source at another folder with older files."""
    moved = tmp_path / "moved"
    moved.mkdir()
    old_file(moved / "notes.md", "the quarterly zephyr review")
    with pg_app(pg_table, [files_source(docs_dir)]) as first:
        first.post("/v1/sources/docs/sync")
    with pg_app(pg_table, [files_source(moved)]) as second:
        assert second.post("/v1/sources/docs/sync").json()["documents"] == 1
        assert second.post("/v1/search", json={"query": "quarterly zephyr"}).json()


@pytest.mark.parametrize("backend", ["memory", pytest.param("pgvector", marks=needs_pg)])
def test_new_indexing_version_means_one_full_sync(
    docs_dir: Path, pg_table: str, backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Item 1: an upgrade that indexes differently (e.g. PDFs in #41) re-reads everything."""
    sources = [files_source(docs_dir)]
    with (
        pg_app(pg_table, sources)
        if backend == "pgvector"
        else TestClient(create_app(OpenRAGConfig(sources=sources)))
    ) as c:
        everything = c.post("/v1/sources/docs/sync").json()["documents"]
        assert c.post("/v1/sources/docs/sync").json()["documents"] == 0
        monkeypatch.setattr("openrag.worker.pipeline.INDEXING_VERSION", 2)
        assert c.post("/v1/sources/docs/sync").json()["documents"] == everything
        assert c.post("/v1/sources/docs/sync").json()["documents"] == 0


def test_settings_fingerprint_ignores_credentials_and_name() -> None:
    from openrag.worker.pipeline import source_settings

    a = files_source(Path("/x"))
    b = files_source(Path("/x"), name="other")
    b.auth = {"token": "rotated"}
    assert source_settings(a) == source_settings(b)
    c = files_source(Path("/y"))
    assert source_settings(a) != source_settings(c)
    d = files_source(Path("/x"), groups={"eng"})
    assert source_settings(a) != source_settings(d)


def test_future_dated_file_does_not_hide_later_edits(tmp_path: Path) -> None:
    """Item 5: the cursor never moves past the time the sync started."""
    import time

    docs = tmp_path / "docs"
    docs.mkdir()
    future = docs / "future.md"
    future.write_text("from the future")
    ahead = time.time() + 86_400
    os.utime(future, (ahead, ahead))
    (docs / "plain.md").write_text("plain")
    with TestClient(create_app(OpenRAGConfig(sources=[files_source(docs)]))) as c:
        cursor = c.post("/v1/sources/docs/sync").json()["cursor"]
        assert float(cursor.split("|", 1)[0]) <= time.time()
        edited = docs / "plain.md"
        edited.write_text("plain, edited with the word zephyr")
        os.utime(edited, (time.time() + 5, time.time() + 5))
        assert c.post("/v1/sources/docs/sync").json()["documents"] >= 1
        assert c.post("/v1/search", json={"query": "zephyr"}).json()


def test_sync_in_progress_and_unavailable_source_have_different_codes(
    docs_dir: Path, tmp_path: Path
) -> None:
    """Minor: 423 for "already syncing", 409 for "fix the source"."""
    from openrag.core.interfaces import SyncInProgress

    class Busy:
        async def get(self, source: str) -> None:
            return None

        async def all(self) -> dict[str, object]:
            return {}

        def lock(self, source: str) -> object:
            raise SyncInProgress(source)

    app = create_app(
        OpenRAGConfig(sources=[files_source(docs_dir), files_source(tmp_path / "gone", "gone")])
    )
    with TestClient(app) as c:
        assert c.post("/v1/sources/gone/sync").status_code == 409
        app.state.sync_state = Busy()
        r = c.post("/v1/sources/docs/sync")
        assert r.status_code == 423
        assert "already in progress" in r.json()["detail"]


# -- Spec 018: warn when a source's settings haven't been applied by a sync yet --------

import logging  # noqa: E402


def startup_warnings(caplog: pytest.LogCaptureFixture, source: str) -> list[str]:
    """Warnings the app logged about ``source`` (logger openrag.api.app)."""
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "openrag.api.app"
        and r.levelno == logging.WARNING
        and r.getMessage().startswith(f"Source '{source}':")
    ]


def drop_sync_state_table(table: str) -> None:
    import psycopg
    from psycopg import sql

    assert PG_URL
    with psycopg.connect(PG_URL, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP TABLE {}").format(sql.Identifier(f"{table}_sync_state")))


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_startup_warns_about_a_changed_access_until_synced(
    two_sources: tuple[Path, Path], pg_table: str, caplog: pytest.LogCaptureFixture, _: int
) -> None:
    """US1.1, US1.2, Principle I: a source just restricted to a group is reported."""
    restricted, _folder = two_sources
    caplog.set_level(logging.WARNING, logger="openrag.api.app")
    with pg_app(pg_table, [files_source(restricted, name="ledger")]) as first:
        assert first.post("/v1/sources/ledger/sync").status_code == 200
    caplog.clear()
    changed = [files_source(restricted, name="ledger", groups={"payments"})]
    with pg_app(pg_table, changed) as second:  # restart with the access restricted
        [warning] = startup_warnings(caplog, "ledger")
        assert "settings (including access) changed since its last sync at " in warning
        assert "may still have the old access" in warning
        assert warning.endswith("Sync it: POST /v1/sources/ledger/sync")
        assert "payments" not in warning  # FR-005
        assert second.post("/v1/sources/ledger/sync").status_code == 200
    caplog.clear()
    with pg_app(pg_table, changed):
        assert startup_warnings(caplog, "ledger") == []


@pytest.mark.parametrize("backend", ["memory", pytest.param("pgvector", marks=needs_pg)])
def test_startup_warns_about_a_never_synced_source(
    docs_dir: Path, pg_table: str, caplog: pytest.LogCaptureFixture, backend: str
) -> None:
    """US1.3: no recorded sync."""
    caplog.set_level(logging.WARNING, logger="openrag.api.app")
    sources = [files_source(docs_dir)]
    app = (
        pg_app(pg_table, sources)
        if backend == "pgvector"
        else TestClient(create_app(OpenRAGConfig(sources=sources)))
    )
    with app:
        [warning] = startup_warnings(caplog, "docs")
        assert "no sync is recorded for it" in warning
        assert warning.endswith("Sync it: POST /v1/sources/docs/sync")


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_no_startup_warnings_when_every_source_is_synced(
    docs_dir: Path, tmp_path: Path, pg_table: str, caplog: pytest.LogCaptureFixture, _: int
) -> None:
    """US1.4 / FR-003 / SC-002."""
    other = tmp_path / "other"
    other.mkdir()
    (other / "note.md").write_text("another source")
    sources = [files_source(docs_dir), files_source(other, name="other", groups={"eng"})]
    with pg_app(pg_table, sources) as first:
        for name in ("docs", "other"):
            assert first.post(f"/v1/sources/{name}/sync").status_code == 200
    caplog.set_level(logging.WARNING, logger="openrag.api.app")
    caplog.clear()
    with pg_app(pg_table, sources):
        assert startup_warnings(caplog, "docs") == startup_warnings(caplog, "other") == []


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_startup_warns_about_a_changed_include(
    docs_dir: Path, pg_table: str, caplog: pytest.LogCaptureFixture, _: int
) -> None:
    """Edge case: only a non-access setting changed; still reported.

    The fingerprint can't tell which setting changed, so a source with configured access
    (every files source) still gets the "(including access)" wording (contract).
    """
    with pg_app(pg_table, [files_source(docs_dir)]) as first:
        first.post("/v1/sources/docs/sync")
    md_only = files_source(docs_dir)
    md_only.options["include"] = ["**/*.md"]
    caplog.set_level(logging.WARNING, logger="openrag.api.app")
    caplog.clear()
    with pg_app(pg_table, [md_only]):
        [warning] = startup_warnings(caplog, "docs")
        assert "changed since its last sync at " in warning


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_upgrade_from_an_index_without_sync_state_is_reported(
    docs_dir: Path, pg_table: str, caplog: pytest.LogCaptureFixture, _: int
) -> None:
    """US1.3, the issue's case: chunks exist, but no sync is recorded for them."""
    with pg_app(pg_table, [files_source(docs_dir)]) as first:
        first.post("/v1/sources/docs/sync")
    drop_sync_state_table(pg_table)  # as if indexed by a version before spec 006
    caplog.set_level(logging.WARNING, logger="openrag.api.app")
    caplog.clear()
    with pg_app(pg_table, [files_source(docs_dir)]) as upgraded:
        assert upgraded.post("/v1/search", json={"query": "exponential backoff"}).json()
        [warning] = startup_warnings(caplog, "docs")
        assert "no sync is recorded for it" in warning
        assert upgraded.get("/v1/sources").json()[0]["settings_applied"] is False


def sync_state_rows(table: str) -> list[tuple[object, ...]]:
    import psycopg
    from psycopg import sql

    assert PG_URL
    with psycopg.connect(PG_URL) as conn:
        query = sql.SQL("SELECT * FROM {} ORDER BY source").format(
            sql.Identifier(f"{table}_sync_state")
        )
        return conn.execute(query).fetchall()


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_startup_check_changes_nothing(
    two_sources: tuple[Path, Path], pg_table: str, caplog: pytest.LogCaptureFixture, _: int
) -> None:
    """FR-006, FR-007: reporting writes nothing, syncs nothing and hides nothing."""
    restricted, _folder = two_sources
    query = {"query": "ledger reconciliation"}
    member = {"X-OpenRAG-User": "carol", "X-OpenRAG-Groups": "payments"}
    bob = {"X-OpenRAG-User": "bob"}
    with pg_app(pg_table, [files_source(restricted, name="ledger")]) as first:
        first.post("/v1/sources/ledger/sync")
        before = sync_state_rows(pg_table)
        seen = [first.post("/v1/search", json=query, headers=h).json() for h in (member, bob)]
    caplog.set_level(logging.WARNING, logger="openrag.api.app")
    caplog.clear()
    changed = [files_source(restricted, name="ledger", groups={"payments"})]
    with pg_app(pg_table, changed) as second:
        assert startup_warnings(caplog, "ledger")
        assert sync_state_rows(pg_table) == before
        # Warn only (spec decision 3): until synced, search is as it was.
        assert [second.post("/v1/search", json=query, headers=h).json() for h in (member, bob)] == (
            seen
        )


def listed(c: TestClient, name: str) -> dict[str, object]:
    return next(s for s in c.get("/v1/sources").json() if s["name"] == name)  # type: ignore[no-any-return]


@pytest.mark.parametrize("backend", ["memory", pytest.param("pgvector", marks=needs_pg)])
def test_sources_show_whether_settings_are_applied(
    two_sources: tuple[Path, Path], pg_table: str, backend: str
) -> None:
    """US2.2, US2.4, FR-004: false until a sync succeeds, then true with no restart."""
    import shutil

    from openrag.worker.pipeline import source_settings

    restricted, _folder = two_sources
    sources = [files_source(restricted, name="ledger", groups={"payments"})]
    with (
        pg_app(pg_table, sources)
        if backend == "pgvector"
        else TestClient(create_app(OpenRAGConfig(sources=sources)))
    ) as c:
        ledger = listed(c, "ledger")
        assert (ledger["settings_applied"], ledger["last_sync"]) == (False, None)
        assert c.post("/v1/sources/ledger/sync").status_code == 200
        assert listed(c, "ledger")["settings_applied"] is True
        assert source_settings(sources[0]) not in c.get("/v1/sources").text  # FR-005
        # US2.3: a failed sync doesn't make a not-applied source look applied.
        moved = restricted.with_name("moved")
        shutil.move(restricted, moved)
        c.app.state.config = OpenRAGConfig(  # type: ignore[attr-defined]
            sources=[files_source(restricted, name="ledger", groups={"eng"})]
        )
        assert listed(c, "ledger")["settings_applied"] is False
        assert c.post("/v1/sources/ledger/sync").status_code == 409
        assert listed(c, "ledger")["settings_applied"] is False


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_sources_show_a_changed_access_as_not_applied_after_restart(
    two_sources: tuple[Path, Path], pg_table: str, _: int
) -> None:
    """US2.1: not applied, with the last sync still shown; a sync makes it applied."""
    restricted, _folder = two_sources
    with pg_app(pg_table, [files_source(restricted, name="ledger")]) as first:
        first.post("/v1/sources/ledger/sync")
        last = listed(first, "ledger")["last_sync"]
    changed = [files_source(restricted, name="ledger", groups={"payments"})]
    with pg_app(pg_table, changed) as second:
        ledger = listed(second, "ledger")
        assert (ledger["settings_applied"], ledger["last_sync"]) == (False, last)
        second.post("/v1/sources/ledger/sync")
        assert listed(second, "ledger")["settings_applied"] is True


@pytest.mark.parametrize("_", [pytest.param(0, marks=needs_pg)])
def test_a_sync_on_one_instance_shows_as_applied_on_another(
    two_sources: tuple[Path, Path], pg_table: str, _: int
) -> None:
    """US2.5 / SC-003: two instances sharing the index, one syncs."""
    restricted, _folder = two_sources
    with pg_app(pg_table, [files_source(restricted, name="ledger")]) as first:
        first.post("/v1/sources/ledger/sync")
    changed = [files_source(restricted, name="ledger", groups={"payments"})]
    with pg_app(pg_table, changed) as a, pg_app(pg_table, changed) as b:
        assert listed(b, "ledger")["settings_applied"] is False
        assert a.post("/v1/sources/ledger/sync").status_code == 200
        assert listed(b, "ledger")["settings_applied"] is True
