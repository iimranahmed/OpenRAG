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
    assert c.post("/v1/query", json={"question": "hi"}).status_code == 501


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
        second.app.state.cursors["ledger"] = cursor  # type: ignore[attr-defined]
        assert second.post("/v1/sources/ledger/sync").json()["documents"] == 1
        assert second.post("/v1/search", json=query, headers=member).json()
        assert bool(second.post("/v1/search", json=query, headers=bob).json()) is bob_sees_it
