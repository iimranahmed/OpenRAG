"""The keyword search benchmark (spec 015): generator unit tests, and a small end-to-end
run against Postgres when OPENRAG_TEST_PG_URL is set."""

import json
import os
from collections import Counter

import pytest

from benchmarks import keyword_search as kb


def test_same_seed_and_size_give_the_same_corpus_and_questions() -> None:
    assert list(kb.generate_rows(500, seed=3)) == list(kb.generate_rows(500, seed=3))
    assert kb.questions(500, seed=3) == kb.questions(500, seed=3)
    assert list(kb.generate_rows(500, seed=3)) != list(kb.generate_rows(500, seed=4))


def test_word_distribution_is_skewed_with_planted_rare_terms() -> None:
    rows = list(kb.generate_rows(2000, seed=15))
    assert len(rows) == 2000 and len({r.id for r in rows}) == 2000
    df: Counter[str] = Counter()
    for r in rows:
        df.update(set(r.content.split()))
    [(_, top)] = df.most_common(1)
    assert top > 0.5 * len(rows)
    for term, ids in kb.planted(2000).items():
        assert 0 < df[term] <= 50
        holders = {r.id for r in rows if term in r.content.split()}
        assert holders == set(ids)


def test_sources_and_permissions_have_the_planned_mix() -> None:
    rows = list(kb.generate_rows(5000, seed=15))
    sources = Counter(r.document_id.split(":", 1)[0] for r in rows)
    assert set(sources) == {"docs", "code", "jira", "tiny"}
    assert sources["tiny"] <= 0.01 * len(rows)
    narrow = sum(1 for r in rows if "narrow" in r.groups)
    assert 0.005 * len(rows) <= narrow <= 0.015 * len(rows)
    assert not any(r.public for r in rows if r.document_id.startswith("jira:"))
    # Planted rows are visible to the broad user, so their recall can be measured.
    planted_ids = {i for ids in kb.planted(5000).values() for i in ids}
    broad = kb.USERS["broad"]
    assert all(r.public or set(r.groups) & set(broad.groups) for r in rows if r.id in planted_ids)


def test_every_question_kind_is_present() -> None:
    kinds = {q.kind for q in kb.questions(2000, seed=15)}
    assert kinds == set(kb.KINDS)
    assert "no_access" in kinds


def test_refuses_to_run_without_its_own_database_url(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv(kb.ENV_URL, raising=False)
    assert kb.main(["--chunks", "1000"]) == 2
    assert kb.ENV_URL in capsys.readouterr().err


PG_URL = os.environ.get("OPENRAG_TEST_PG_URL")


def bench_tables() -> list[str]:
    import psycopg

    assert PG_URL
    with psycopg.connect(PG_URL) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE tablename LIKE 'bench_kw_%'"
        ).fetchall()
    return [r[0] for r in rows]


@pytest.mark.parametrize("mode", [[], ["--baseline"]])
@pytest.mark.integration
@pytest.mark.skipif(not PG_URL, reason="OPENRAG_TEST_PG_URL not set")
def test_small_run_reports_every_kind_and_cleans_up(  # type: ignore[no-untyped-def]
    monkeypatch, tmp_path, capsys, mode
) -> None:
    assert PG_URL
    monkeypatch.setenv(kb.ENV_URL, PG_URL)
    before = bench_tables()
    out = tmp_path / "report.json"
    assert kb.main(["--chunks", "2000", "--repeat", "2", "--json", str(out), *mode]) == 0
    report = json.loads(out.read_text())
    assert {q["kind"] for q in report["questions"]} == set(kb.KINDS)
    assert all(q["hidden_returned"] == 0 for q in report["questions"])
    assert all(q["results"] == q["expected"] for q in report["questions"])
    assert report["explain_common"]
    assert "overall" in capsys.readouterr().out
    assert bench_tables() == before  # SC-005: its own table is gone


@pytest.mark.integration
@pytest.mark.skipif(not PG_URL, reason="OPENRAG_TEST_PG_URL not set")
def test_keep_leaves_the_table_for_inspection(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    assert PG_URL
    monkeypatch.setenv(kb.ENV_URL, PG_URL)
    before = set(bench_tables())
    try:
        assert kb.main(["--chunks", "1000", "--repeat", "1", "--keep"]) == 0
        [table] = {t for t in set(bench_tables()) - before if not t.endswith("_sync_state")}
        assert table in capsys.readouterr().err
    finally:
        for t in set(bench_tables()) - before:
            if not t.endswith("_sync_state"):
                kb._drop(PG_URL, t)  # drops its sync-state table too
