"""Offline, deterministic tests for the PostgresStore row-mapping helpers.

No live database connection is used or required here — these test the pure
functions/staticmethods that convert between Postgres row shapes and Memzia's
``Record`` dict, which is where a real correctness bug (wrong column, wrong
type conversion) would most likely hide. A full live contract test (matching
the same coverage as ``tests/test_store.py`` for ``SQLiteStore``) lives in
``tests/test_postgres_store_live.py`` and only runs when a real database URL
is provided — that test needs a real Postgres+pgvector instance to be
meaningful, so it does not belong in this deterministic, offline suite.
"""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pytest

pytest.importorskip("psycopg")

from memzia.store.postgres_store import (  # noqa: E402
    PostgresStore,
    _iso,
    _to_ndarray,
)


def test_iso_passes_through_none():
    assert _iso(None) is None


def test_iso_converts_datetime_to_isoformat_string():
    dt = datetime(2026, 1, 1, 12, 30, tzinfo=timezone.utc)
    assert _iso(dt) == dt.isoformat()
    assert isinstance(_iso(dt), str)


def test_iso_passes_through_plain_string():
    assert _iso("already-a-string") == "already-a-string"


def test_to_ndarray_from_real_ndarray():
    arr = np.array([1.0, 2.0, 3.0], dtype=np.float64)
    result = _to_ndarray(arr)
    assert isinstance(result, np.ndarray)
    assert result.dtype == np.float32
    assert list(result) == [1.0, 2.0, 3.0]


def test_to_ndarray_from_pgvector_like_object():
    class FakeVector:
        def to_list(self):
            return [4.0, 5.0, 6.0]

    result = _to_ndarray(FakeVector())
    assert isinstance(result, np.ndarray)
    assert list(result) == [4.0, 5.0, 6.0]


def test_to_ndarray_from_plain_list():
    result = _to_ndarray([7.0, 8.0])
    assert isinstance(result, np.ndarray)
    assert list(result) == [7.0, 8.0]


def test_row_to_record_maps_every_field_and_normalises_types():
    created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    superseded = datetime(2026, 1, 2, tzinfo=timezone.utc)

    class FakeVector:
        def to_list(self):
            return [1.0, 0.0]

    row = {
        "id": "abc123",
        "user_id": "u1",
        "session_id": "s1",
        "content": "hello",
        "embedding": FakeVector(),
        "subject_tag": None,
        "status": "superseded",
        "superseded_by": "def456",
        "superseded_at": superseded,
        "tombstoned_at": None,
        "tombstone_reason": None,
        "derived_from": ["src1", "src2"],
        "created_at": created,
    }

    record = PostgresStore._row_to_record(row)

    assert record["id"] == "abc123"
    assert record["status"] == "superseded"
    assert record["superseded_by"] == "def456"
    assert isinstance(record["embedding"], np.ndarray)
    assert list(record["embedding"]) == [1.0, 0.0]
    # Timestamps are normalised to ISO strings, matching SQLiteStore's format
    # exactly so records are interchangeable across backends.
    assert record["created_at"] == created.isoformat()
    assert record["superseded_at"] == superseded.isoformat()
    assert record["tombstoned_at"] is None
    assert record["derived_from"] == ["src1", "src2"]


def test_import_error_has_actionable_message_when_extra_missing(monkeypatch):
    """Simulate the extra not being installed: the ImportError must be clear."""
    import builtins

    real_import = builtins.__import__

    def blocking_import(name, *args, **kwargs):
        if name == "psycopg":
            raise ImportError("simulated: psycopg not installed")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocking_import)

    import importlib
    import sys

    sys.modules.pop("memzia.store.postgres_store", None)
    with pytest.raises(ImportError, match=r'pip install "memzia\[postgres\]"'):
        importlib.import_module("memzia.store.postgres_store")

    # Restore for any subsequent tests in this process.
    monkeypatch.undo()
    sys.modules.pop("memzia.store.postgres_store", None)
    importlib.import_module("memzia.store.postgres_store")
