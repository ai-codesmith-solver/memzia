"""SQLiteStore conformance against the BaseStore interface."""

from __future__ import annotations

import uuid

from conftest import FakeEmbedder
from memzia.ledger import STATUS_ACTIVE


def _record(embedder, user, content, **extra):  # type: ignore[no-untyped-def]
    record = {
        "id": uuid.uuid4().hex,
        "user_id": user,
        "session_id": None,
        "content": content,
        "embedding": embedder.embed(content),
        "subject_tag": None,
        "status": STATUS_ACTIVE,
        "superseded_by": None,
        "superseded_at": None,
        "tombstoned_at": None,
        "tombstone_reason": None,
        "derived_from": None,
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    record.update(extra)
    return record


def test_add_and_get_by_id_roundtrip(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    rec = _record(embedder, "u", "hello world", derived_from=["x", "y"])
    returned_id = store.add(rec)

    assert returned_id == rec["id"]
    fetched = store.get_by_id(rec["id"])
    assert fetched is not None
    assert fetched["content"] == "hello world"
    assert fetched["derived_from"] == ["x", "y"]
    assert fetched["status"] == STATUS_ACTIVE


def test_get_by_id_missing_returns_none(store):  # type: ignore[no-untyped-def]
    assert store.get_by_id("nope") is None


def test_list_all_returns_every_status(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    a = _record(embedder, "u", "active one")
    b = _record(embedder, "u", "superseded one", status="superseded")
    c = _record(embedder, "u", "tombstoned one", status="tombstoned")
    for rec in (a, b, c):
        store.add(rec)

    statuses = {r["id"]: r["status"] for r in store.list_all("u")}
    assert statuses[a["id"]] == "active"
    assert statuses[b["id"]] == "superseded"
    assert statuses[c["id"]] == "tombstoned"


def test_mark_superseded_sets_pointer_and_status(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    old = _record(embedder, "u", "old")
    new = _record(embedder, "u", "new")
    store.add(old)
    store.add(new)

    store.mark_superseded(old["id"], superseded_by=new["id"])

    fetched = store.get_by_id(old["id"])
    assert fetched["status"] == "superseded"
    assert fetched["superseded_by"] == new["id"]
    assert fetched["superseded_at"] is not None


def test_mark_tombstoned_sets_reason(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    rec = _record(embedder, "u", "to forget")
    store.add(rec)

    store.mark_tombstoned(rec["id"], reason="user requested")

    fetched = store.get_by_id(rec["id"])
    assert fetched["status"] == "tombstoned"
    assert fetched["tombstone_reason"] == "user requested"
    assert fetched["tombstoned_at"] is not None


def test_query_active_only_returns_active(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    active = _record(embedder, "u", "active fact")
    superseded = _record(embedder, "u", "superseded fact", status="superseded")
    store.add(active)
    store.add(superseded)

    ids = {r["id"] for r in store.query_active("u", embedder.embed("fact"), top_k=10)}
    assert active["id"] in ids
    assert superseded["id"] not in ids


def test_get_active_by_subject_filters_active(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    active = _record(embedder, "u", "topic fact")
    tombstoned = _record(embedder, "u", "topic fact old", status="tombstoned")
    store.add(active)
    store.add(tombstoned)

    results = store.get_active_by_subject(
        "u", None, embedder.embed("topic"), limit=10
    )
    ids = {r["id"] for r in results}
    assert active["id"] in ids
    assert tombstoned["id"] not in ids


def test_get_all_active_scopes_by_session(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    perm = _record(embedder, "u", "permanent", session_id=None)
    sess = _record(embedder, "u", "session-scoped", session_id="s1")
    store.add(perm)
    store.add(sess)

    all_active = {r["id"] for r in store.get_all_active("u")}
    assert {perm["id"], sess["id"]} <= all_active

    session_only = {r["id"] for r in store.get_all_active("u", session_id="s1")}
    assert session_only == {sess["id"]}


def test_promote_session_to_permanent(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    sess = _record(embedder, "u", "session fact", session_id="s1")
    store.add(sess)

    promoted = store.promote_session_to_permanent("u", "s1")

    assert promoted == [sess["id"]]
    assert store.get_by_id(sess["id"])["session_id"] is None
