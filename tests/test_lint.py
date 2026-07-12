"""lint(): orphan chains, and the tombstone-guarantee violation (hard failure)."""

from __future__ import annotations

import uuid

from conftest import FakeEmbedder
from memzia import cli
from memzia.lint import lint_ledger
from memzia.store.sqlite_store import SQLiteStore


def _record(embedder, user, content, **extra):  # type: ignore[no-untyped-def]
    record = {
        "id": uuid.uuid4().hex,
        "user_id": user,
        "session_id": None,
        "content": content,
        "embedding": embedder.embed(content),
        "subject_tag": None,
        "status": "active",
        "superseded_by": None,
        "superseded_at": None,
        "tombstoned_at": None,
        "tombstone_reason": None,
        "derived_from": None,
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    record.update(extra)
    return record


def test_lint_reports_dangling_superseded_by(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    broken = _record(
        embedder, "u", "orphan", status="superseded",
        superseded_by="does-not-exist",
    )
    store.add(broken)

    report = lint_ledger(store, "u", classifier=None)

    assert len(report["orphans"]) == 1
    assert report["orphans"][0]["id"] == broken["id"]
    assert report["clean"] is False


def test_lint_reports_multi_hop_chain(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    c = _record(embedder, "u", "current active tip", status="active")
    b = _record(
        embedder, "u", "intermediate", status="superseded", superseded_by=c["id"]
    )
    a = _record(
        embedder, "u", "oldest", status="superseded", superseded_by=b["id"]
    )
    for rec in (c, b, a):
        store.add(rec)

    report = lint_ledger(store, "u", classifier=None)

    # A points at B, but B is itself superseded -> chain longer than one hop.
    orphan_ids = {o["id"] for o in report["orphans"]}
    assert a["id"] in orphan_ids


def test_lint_reports_tombstone_guarantee_violation(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    tombstoned = _record(embedder, "u", "forgotten source", status="tombstoned")
    derived = _record(
        embedder, "u", "derived from a forgotten memory",
        derived_from=[tombstoned["id"]],
    )
    store.add(tombstoned)
    store.add(derived)

    report = lint_ledger(store, "u", classifier=None)

    assert len(report["tombstone_violations"]) == 1
    violation = report["tombstone_violations"][0]
    assert violation["id"] == derived["id"]
    assert violation["derived_from_id"] == tombstoned["id"]
    assert report["clean"] is False


def test_lint_clean_ledger_is_clean(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    store.add(_record(embedder, "u", "a healthy active memory"))

    report = lint_ledger(store, "u", classifier=None)

    assert report["orphans"] == []
    assert report["tombstone_violations"] == []
    assert report["clean"] is True


def test_cli_lint_exits_nonzero_on_tombstone_violation(tmp_path):  # type: ignore[no-untyped-def]
    db_path = str(tmp_path / "ledger.db")
    embedder = FakeEmbedder()

    populate = SQLiteStore(db_path)
    tombstoned = _record(embedder, "u", "forgotten source", status="tombstoned")
    derived = _record(
        embedder, "u", "derived from forgotten", derived_from=[tombstoned["id"]]
    )
    populate.add(tombstoned)
    populate.add(derived)
    populate.close()

    exit_code = cli.main(["--db", db_path, "lint", "--user", "u"])
    assert exit_code == 1


def test_cli_lint_exits_zero_on_clean_ledger(tmp_path):  # type: ignore[no-untyped-def]
    db_path = str(tmp_path / "ledger.db")
    embedder = FakeEmbedder()
    populate = SQLiteStore(db_path)
    populate.add(_record(embedder, "u", "healthy memory"))
    populate.close()

    exit_code = cli.main(["--db", db_path, "lint", "--user", "u"])
    assert exit_code == 0
