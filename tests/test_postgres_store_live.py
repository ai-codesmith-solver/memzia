"""Live integration test: PostgresStore against a REAL Postgres+pgvector instance.

This is intentionally NOT part of the deterministic, offline unit suite's
guarantee — it needs a real database to be meaningful, exactly like
``benchmark/`` needs a real OpenAI key. It is skipped automatically (not
failed) whenever no database URL is configured, so ``pytest tests/`` stays
green and offline for every contributor and in CI by default.

To run it:

    # add to .env: MEMZIA_TEST_DATABASE_URL=postgresql://user:pass@host/db
    pytest tests/test_postgres_store_live.py -v

Coverage mirrors ``tests/test_store.py`` (the SQLiteStore contract tests) so
the two backends are held to the identical bar.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("psycopg")


def _load_dotenv_if_needed() -> None:
    if os.environ.get("MEMZIA_TEST_DATABASE_URL"):
        return
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv_if_needed()

pytestmark = pytest.mark.skipif(
    not os.environ.get("MEMZIA_TEST_DATABASE_URL"),
    reason="MEMZIA_TEST_DATABASE_URL not set — live Postgres test skipped",
)

_EMBED_DIM = 64


def _embed(text: str) -> Any:
    import numpy as np

    v = np.zeros(_EMBED_DIM, dtype=np.float32)
    for token in text.lower().split():
        h = 0
        for ch in token:
            h = (h * 131 + ord(ch)) & 0xFFFFFFFF
        v[h % _EMBED_DIM] += 1.0
    return v


def _record(user: str, content: str, **extra: Any) -> dict[str, Any]:
    record = {
        "id": uuid.uuid4().hex,
        "user_id": user,
        "session_id": None,
        "content": content,
        "embedding": _embed(content),
        "subject_tag": None,
        "status": "active",
        "superseded_by": None,
        "superseded_at": None,
        "tombstoned_at": None,
        "tombstone_reason": None,
        "derived_from": None,
        "created_at": None,
    }
    record.update(extra)
    return record


@pytest.fixture(scope="module")
def pg_store():  # type: ignore[no-untyped-def]
    from memzia.store.postgres_store import PostgresStore

    dsn = os.environ["MEMZIA_TEST_DATABASE_URL"]
    store = PostgresStore(dsn, embedding_dim=_EMBED_DIM)
    yield store
    # Leave the database clean, matching the rest of this project's habit of
    # not leaving scratch state behind.
    with store._pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS memories")
    store.close()


@pytest.fixture(autouse=True)
def _clean_table(pg_store):  # type: ignore[no-untyped-def]
    """Isolate each test: truncate before it runs."""
    with pg_store._pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE memories")
    yield


def test_add_and_get_by_id_roundtrip(pg_store):  # type: ignore[no-untyped-def]
    rec = _record("u", "hello world", derived_from=["x", "y"])
    returned_id = pg_store.add(rec)

    assert returned_id == rec["id"]
    fetched = pg_store.get_by_id(rec["id"])
    assert fetched is not None
    assert fetched["content"] == "hello world"
    assert fetched["derived_from"] == ["x", "y"]
    assert fetched["status"] == "active"


def test_get_by_id_missing_returns_none(pg_store):  # type: ignore[no-untyped-def]
    assert pg_store.get_by_id("does-not-exist") is None


def test_list_all_returns_every_status(pg_store):  # type: ignore[no-untyped-def]
    a = _record("u", "active one")
    b = _record("u", "superseded one", status="superseded")
    c = _record("u", "tombstoned one", status="tombstoned")
    for rec in (a, b, c):
        pg_store.add(rec)

    statuses = {r["id"]: r["status"] for r in pg_store.list_all("u")}
    assert statuses[a["id"]] == "active"
    assert statuses[b["id"]] == "superseded"
    assert statuses[c["id"]] == "tombstoned"


def test_mark_superseded_sets_pointer_and_status(pg_store):  # type: ignore[no-untyped-def]
    old = _record("u", "old")
    new = _record("u", "new")
    pg_store.add(old)
    pg_store.add(new)

    pg_store.mark_superseded(old["id"], superseded_by=new["id"])

    fetched = pg_store.get_by_id(old["id"])
    assert fetched["status"] == "superseded"
    assert fetched["superseded_by"] == new["id"]
    assert fetched["superseded_at"] is not None


def test_mark_tombstoned_sets_reason(pg_store):  # type: ignore[no-untyped-def]
    rec = _record("u", "to forget")
    pg_store.add(rec)

    pg_store.mark_tombstoned(rec["id"], reason="user requested")

    fetched = pg_store.get_by_id(rec["id"])
    assert fetched["status"] == "tombstoned"
    assert fetched["tombstone_reason"] == "user requested"
    assert fetched["tombstoned_at"] is not None


def test_query_active_only_returns_active(pg_store):  # type: ignore[no-untyped-def]
    active = _record("u", "active fact")
    superseded = _record("u", "superseded fact", status="superseded")
    pg_store.add(active)
    pg_store.add(superseded)

    ids = {r["id"] for r in pg_store.query_active("u", _embed("fact"), top_k=10)}
    assert active["id"] in ids
    assert superseded["id"] not in ids
    assert "status = 'active'" in pg_store._last_active_sql


def test_get_active_by_subject_filters_active(pg_store):  # type: ignore[no-untyped-def]
    active = _record("u", "topic fact")
    tombstoned = _record("u", "topic fact old", status="tombstoned")
    pg_store.add(active)
    pg_store.add(tombstoned)

    results = pg_store.get_active_by_subject("u", None, _embed("topic"), limit=10)
    ids = {r["id"] for r in results}
    assert active["id"] in ids
    assert tombstoned["id"] not in ids
    for r in results:
        assert "score" in r


def test_get_all_active_scopes_by_session(pg_store):  # type: ignore[no-untyped-def]
    perm = _record("u", "permanent", session_id=None)
    sess = _record("u", "session-scoped", session_id="s1")
    pg_store.add(perm)
    pg_store.add(sess)

    all_active = {r["id"] for r in pg_store.get_all_active("u")}
    assert {perm["id"], sess["id"]} <= all_active

    session_only = {r["id"] for r in pg_store.get_all_active("u", session_id="s1")}
    assert session_only == {sess["id"]}


def test_promote_session_to_permanent(pg_store):  # type: ignore[no-untyped-def]
    sess = _record("u", "session fact", session_id="s1")
    pg_store.add(sess)

    promoted = pg_store.promote_session_to_permanent("u", "s1")

    assert promoted == [sess["id"]]
    assert pg_store.get_by_id(sess["id"])["session_id"] is None


# ---------------------------------------------------------------------------
# Full-engine tests: Memzia's actual remember/recall/forget/improve/lint logic
# running on top of PostgresStore, not just the store's isolated CRUD methods.
# Uses the same offline fakes as the rest of the suite (conftest.py) so no
# OpenAI call is made — only the database connection is real.
# ---------------------------------------------------------------------------


def _fake_memzia(pg_store):  # type: ignore[no-untyped-def]
    from conftest import FakeClassifier, FakeEmbedder, FakeEnricher
    from memzia import Memzia

    return Memzia(
        store=pg_store,
        embedder=FakeEmbedder(),
        classifier=FakeClassifier(),
        enricher=FakeEnricher(),
    )


def test_engine_remember_recall_forget_against_postgres(pg_store):  # type: ignore[no-untyped-def]
    from conftest import FakeClassifier

    memzia = _fake_memzia(pg_store)
    memzia.classifier = FakeClassifier(rule=lambda new, existing: "contradicts")

    old = memzia.remember("Client prefers SSO login.", user_id="eng")
    new = memzia.remember("Client prefers email/password login.", user_id="eng")
    assert old["id"] in new["superseded"]

    recalled = memzia.recall("login method", user_id="eng")
    assert any("email/password" in r["content"] for r in recalled)
    assert not any("SSO" in r["content"] for r in recalled)

    memzia.forget(user_id="eng", memory_id=new["id"], reason="test cleanup")
    after_forget = memzia.recall("login method", user_id="eng")
    assert new["id"] not in [r["id"] for r in after_forget]


def test_engine_forget_by_description_against_postgres(pg_store, monkeypatch):  # type: ignore[no-untyped-def]
    memzia = _fake_memzia(pg_store)
    target = memzia.remember("Client wants a formal tone.", user_id="eng2")
    memzia.remember("Client's timezone is US Pacific.", user_id="eng2")

    # Deterministically pick the "tone" memory, mirroring tests/test_forget.py's
    # pattern of mocking the LLM-target-selection step (no OpenAI key needed).
    def _pick(description, candidates):  # type: ignore[no-untyped-def]
        for i, c in enumerate(candidates):
            if "tone" in c["content"].lower():
                return i
        return -1

    monkeypatch.setattr(memzia, "_select_forget_target", _pick)

    result = memzia.forget_by_description("drop the tone preference", user_id="eng2")

    assert result["status"] == "tombstoned"
    assert result["id"] == target["id"]
    assert all(
        "tone" not in r["content"].lower()
        for r in memzia.recall("preferences", user_id="eng2")
    )


def test_engine_improve_against_postgres(pg_store):  # type: ignore[no-untyped-def]
    from conftest import FakeEnricher
    from memzia.enrich import EnrichmentProposal, Synthesis

    ids: dict[str, str] = {}

    def proposal_fn(memories):  # type: ignore[no-untyped-def]
        source_ids = [m["id"] for m in memories]
        return EnrichmentProposal(
            syntheses=[
                Synthesis(
                    content="User prefers concise written communication.",
                    source_ids=source_ids,
                    kind="merge",
                )
            ]
        )

    memzia = _fake_memzia(pg_store)
    memzia.enricher = FakeEnricher(proposal_fn=proposal_fn)

    a = memzia.remember("I like short emails.", user_id="eng3")
    b = memzia.remember("Keep messages brief please.", user_id="eng3")
    ids["a"], ids["b"] = a["id"], b["id"]

    result = memzia.improve(user_id="eng3")

    assert len(result["merged"]) == 1
    derived = result["merged"][0]
    assert set(derived["derived_from"]) == {ids["a"], ids["b"]}
    statuses = {r["id"]: r["status"] for r in memzia.inspect("eng3")}
    assert statuses[ids["a"]] == "superseded"
    assert statuses[ids["b"]] == "superseded"


def test_engine_lint_against_postgres(pg_store):  # type: ignore[no-untyped-def]
    memzia = _fake_memzia(pg_store)
    memzia.remember("A healthy active memory.", user_id="eng4")

    report = memzia.lint("eng4")

    assert report["orphans"] == []
    assert report["tombstone_violations"] == []
    assert report["clean"] is True


# ---------------------------------------------------------------------------
# Concurrency: the actual capability PostgresStore adds over SQLiteStore.
# ---------------------------------------------------------------------------


def test_concurrent_writes_are_all_persisted(pg_store):  # type: ignore[no-untyped-def]
    """Many threads writing through the same pool must all land correctly.

    This is the concrete claim behind adding PostgresStore at all: unlike
    SQLiteStore's single lock-guarded connection, a real pool must handle
    concurrent writers without losing, corrupting, or blocking on writes.
    """
    import threading

    n_threads = 20
    errors: list[BaseException] = []

    def _write(i: int) -> None:
        try:
            rec = _record("concurrent_user", f"concurrent fact number {i}")
            pg_store.add(rec)
        except BaseException as exc:  # noqa: BLE001 - capture for the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=_write, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"concurrent writes raised: {errors}"
    all_records = pg_store.list_all("concurrent_user")
    assert len(all_records) == n_threads
    contents = {r["content"] for r in all_records}
    assert contents == {f"concurrent fact number {i}" for i in range(n_threads)}


# ---------------------------------------------------------------------------
# Failure path: pgvector must actually enforce the fixed embedding width.
# ---------------------------------------------------------------------------


def test_embedding_dimension_mismatch_fails_loudly(pg_store):  # type: ignore[no-untyped-def]
    import numpy as np
    import psycopg

    bad_record = _record("dim_test_user", "wrong dimension fact")
    bad_record["embedding"] = np.zeros(_EMBED_DIM * 2, dtype=np.float32)  # wrong width

    with pytest.raises(psycopg.Error):
        pg_store.add(bad_record)


# ---------------------------------------------------------------------------
# CLI: --db must actually route to PostgresStore against a real database, not
# just be detected correctly (that pure-logic part is covered offline in
# tests/test_cli.py).
# ---------------------------------------------------------------------------


def test_cli_inspect_and_lint_work_against_real_postgres(pg_store, capsys):  # type: ignore[no-untyped-def]
    from memzia import cli

    dsn = os.environ["MEMZIA_TEST_DATABASE_URL"]
    pg_store.add(
        {
            "id": "cli-live-test",
            "user_id": "cli_user",
            "session_id": None,
            "content": "a fact stored via the direct store fixture",
            "embedding": _embed("cli fact"),
            "subject_tag": None,
            "status": "active",
            "superseded_by": None,
            "superseded_at": None,
            "tombstoned_at": None,
            "tombstone_reason": None,
            "derived_from": None,
            "created_at": None,
        }
    )

    exit_code = cli.main(["--db", dsn, "inspect", "--user", "cli_user"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "a fact stored via the direct" in out

    exit_code = cli.main(["--db", dsn, "lint", "--user", "cli_user"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "tombstone-guarantee violations: 0" in out
