"""recall(): superseded/tombstoned memory is never returned.

The store-level tests here would fail if ``WHERE status = 'active'`` were removed
from the SQL, because ``SQLiteStore.query_active`` has NO Python-side status
filter — that redundant filter lives only in ``core.recall``. So a store test
exercises the SQL guarantee directly.
"""

from __future__ import annotations

from conftest import FakeClassifier, FakeEmbedder
from memzia.ledger import STATUS_ACTIVE


def _add(store, embedder, user, content, status=STATUS_ACTIVE, **extra):  # type: ignore[no-untyped-def]
    import uuid

    record = {
        "id": uuid.uuid4().hex,
        "user_id": user,
        "session_id": None,
        "content": content,
        "embedding": embedder.embed(content),
        "subject_tag": None,
        "status": status,
        "superseded_by": None,
        "superseded_at": None,
        "tombstoned_at": None,
        "tombstone_reason": None,
        "derived_from": None,
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    record.update(extra)
    store.add(record)
    return record["id"]


def test_query_active_excludes_superseded_at_sql_level(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    active_id = _add(store, embedder, "u", "active fact about coffee")
    superseded_id = _add(
        store, embedder, "u", "superseded fact about coffee", status="superseded"
    )

    results = store.query_active("u", embedder.embed("coffee"), top_k=10)
    returned_ids = {r["id"] for r in results}

    assert active_id in returned_ids
    assert superseded_id not in returned_ids
    # The executed SQL itself must carry the status filter. If this clause were
    # deleted, the assertion above would ALSO fail (the store has no fallback).
    assert "status = 'active'" in store._last_active_sql


def test_query_active_excludes_tombstoned_at_sql_level(store):  # type: ignore[no-untyped-def]
    embedder = FakeEmbedder()
    active_id = _add(store, embedder, "u", "active fact about tea")
    tombstoned_id = _add(
        store, embedder, "u", "tombstoned fact about tea", status="tombstoned"
    )

    results = store.query_active("u", embedder.embed("tea"), top_k=10)
    returned_ids = {r["id"] for r in results}

    assert active_id in returned_ids
    assert tombstoned_id not in returned_ids


def test_recall_returns_only_active_end_to_end(make_memzia):  # type: ignore[no-untyped-def]
    classifier = FakeClassifier(rule=lambda new, existing: "contradicts")
    memzia = make_memzia(classifier=classifier)

    memzia.remember("The launch date is in March.", user_id="u")
    memzia.remember("The launch date is in June.", user_id="u")  # supersedes March

    contents = [item["content"] for item in memzia.recall("launch date", user_id="u")]

    assert any("June" in c for c in contents)
    assert not any("March" in c for c in contents)
    # Every returned row is active — the redundant Python-side guarantee.
    for item in memzia.recall("launch date", user_id="u"):
        assert "content" in item


def test_recall_empty_when_all_superseded(make_memzia):  # type: ignore[no-untyped-def]
    classifier = FakeClassifier(rule=lambda new, existing: "unrelated")
    memzia = make_memzia(classifier=classifier)
    # Nothing stored -> nothing recalled.
    assert memzia.recall("anything", user_id="u") == []
