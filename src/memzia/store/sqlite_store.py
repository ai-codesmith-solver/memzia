"""SQLite-backed ledger store with brute-force vector search.

v1 deliberately avoids a heavyweight vector database: embeddings are stored as
BLOBs and cosine similarity is computed in numpy over the (already active-
filtered) candidate rows. For the local/embedded scale Memzia targets in v1 this
is more than fast enough, and it keeps the dependency surface to ``numpy`` only.

CRITICAL INVARIANT: every method that returns memory to a caller
(``get_active_by_subject``, ``query_active``, ``get_all_active``) puts
``status = 'active'`` in the SQL WHERE clause itself. There is intentionally NO
Python-side status filter in this layer — the redundant Python guarantee lives
in ``core.recall()``. That separation is what makes the store-level test in
``tests/test_recall.py`` meaningful: it calls ``query_active`` directly and would
fail if the SQL clause were ever removed, because nothing else here would catch a
superseded row.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np

from ..ledger import STATUS_ACTIVE
from .base import BaseStore, Record

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id               TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL,
    session_id       TEXT,
    content          TEXT NOT NULL,
    embedding        BLOB NOT NULL,
    subject_tag      TEXT,
    status           TEXT NOT NULL,
    superseded_by    TEXT,
    superseded_at    TEXT,
    tombstoned_at    TEXT,
    tombstone_reason TEXT,
    derived_from     TEXT,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_user_status
    ON memories (user_id, status);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _serialize_embedding(embedding: np.ndarray) -> bytes:
    return np.asarray(embedding, dtype=np.float32).tobytes()


def _deserialize_embedding(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)


def _cosine_similarity(query: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """Cosine similarity between a 1-D query vector and each row of ``matrix``."""
    if matrix.size == 0:
        return np.empty((0,), dtype=np.float32)
    query = np.asarray(query, dtype=np.float32)
    query_norm = np.linalg.norm(query)
    row_norms = np.linalg.norm(matrix, axis=1)
    denom = row_norms * query_norm
    # Guard against zero-norm vectors producing NaNs.
    with np.errstate(divide="ignore", invalid="ignore"):
        sims = np.where(denom > 0, matrix @ query / denom, 0.0)
    return sims.astype(np.float32)


class SQLiteStore(BaseStore):
    """SQLite ledger + numpy brute-force vector search."""

    def __init__(self, db_path: str = "./memzia.db") -> None:
        self.db_path = db_path
        # check_same_thread=False + a lock so a single store instance is safe to
        # reuse across threads (e.g. a CLI process or a simple web handler).
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        # Records the SQL text of the most recent active-returning query, so a
        # test can assert the status filter is present in the executed SQL.
        self._last_active_sql: str = ""
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # -- lifecycle -----------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> SQLiteStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- row helpers ---------------------------------------------------------

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> Record:
        derived_raw = row["derived_from"]
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "session_id": row["session_id"],
            "content": row["content"],
            "embedding": _deserialize_embedding(row["embedding"]),
            "subject_tag": row["subject_tag"],
            "status": row["status"],
            "superseded_by": row["superseded_by"],
            "superseded_at": row["superseded_at"],
            "tombstoned_at": row["tombstoned_at"],
            "tombstone_reason": row["tombstone_reason"],
            "derived_from": json.loads(derived_raw) if derived_raw else None,
            "created_at": row["created_at"],
        }

    def _rank_by_similarity(
        self, rows: list[sqlite3.Row], embedding: np.ndarray, limit: int
    ) -> list[Record]:
        if not rows:
            return []
        matrix = np.vstack([_deserialize_embedding(r["embedding"]) for r in rows])
        sims = _cosine_similarity(embedding, matrix)
        order = np.argsort(-sims)[:limit]
        results: list[Record] = []
        for idx in order:
            record = self._row_to_record(rows[int(idx)])
            record["score"] = float(sims[int(idx)])
            results.append(record)
        return results

    # -- writes --------------------------------------------------------------

    def add(self, record: Record) -> str:
        derived_from = record.get("derived_from")
        params = (
            record["id"],
            record["user_id"],
            record.get("session_id"),
            record["content"],
            _serialize_embedding(record["embedding"]),
            record.get("subject_tag"),
            record.get("status", STATUS_ACTIVE),
            record.get("superseded_by"),
            record.get("superseded_at"),
            record.get("tombstoned_at"),
            record.get("tombstone_reason"),
            json.dumps(derived_from) if derived_from else None,
            record.get("created_at") or _now(),
        )
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO memories (
                    id, user_id, session_id, content, embedding, subject_tag,
                    status, superseded_by, superseded_at, tombstoned_at,
                    tombstone_reason, derived_from, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                params,
            )
            self._conn.commit()
        return str(record["id"])

    def mark_superseded(self, memory_id: str, superseded_by: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE memories
                   SET status = 'superseded',
                       superseded_by = ?,
                       superseded_at = ?
                 WHERE id = ?
                """,
                (superseded_by, _now(), memory_id),
            )
            self._conn.commit()

    def mark_tombstoned(self, memory_id: str, reason: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE memories
                   SET status = 'tombstoned',
                       tombstoned_at = ?,
                       tombstone_reason = ?
                 WHERE id = ?
                """,
                (_now(), reason, memory_id),
            )
            self._conn.commit()

    def promote_session_to_permanent(self, user_id: str, session_id: str) -> list[str]:
        with self._lock:
            cursor = self._conn.execute(
                """
                SELECT id FROM memories
                 WHERE user_id = ? AND session_id = ? AND status = 'active'
                """,
                (user_id, session_id),
            )
            ids = [row["id"] for row in cursor.fetchall()]
            if ids:
                self._conn.execute(
                    """
                    UPDATE memories
                       SET session_id = NULL
                     WHERE user_id = ? AND session_id = ? AND status = 'active'
                    """,
                    (user_id, session_id),
                )
                self._conn.commit()
        return ids

    # -- active-returning reads (SQL-level status filter) --------------------

    def get_active_by_subject(
        self,
        user_id: str,
        subject_tag: Optional[str],
        embedding: np.ndarray,
        limit: int,
    ) -> list[Record]:
        if subject_tag is None:
            sql = (
                "SELECT * FROM memories "
                "WHERE user_id = ? AND status = 'active'"
            )
            args: tuple[Any, ...] = (user_id,)
        else:
            sql = (
                "SELECT * FROM memories "
                "WHERE user_id = ? AND status = 'active' AND subject_tag = ?"
            )
            args = (user_id, subject_tag)
        self._last_active_sql = sql
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return self._rank_by_similarity(rows, embedding, limit)

    def query_active(
        self, user_id: str, embedding: np.ndarray, top_k: int
    ) -> list[Record]:
        sql = "SELECT * FROM memories WHERE user_id = ? AND status = 'active'"
        self._last_active_sql = sql
        with self._lock:
            rows = self._conn.execute(sql, (user_id,)).fetchall()
        return self._rank_by_similarity(rows, embedding, top_k)

    def get_all_active(
        self, user_id: str, session_id: Optional[str] = None
    ) -> list[Record]:
        if session_id is None:
            sql = (
                "SELECT * FROM memories "
                "WHERE user_id = ? AND status = 'active' "
                "ORDER BY created_at DESC"
            )
            args: tuple[Any, ...] = (user_id,)
        else:
            sql = (
                "SELECT * FROM memories "
                "WHERE user_id = ? AND status = 'active' AND session_id = ? "
                "ORDER BY created_at DESC"
            )
            args = (user_id, session_id)
        self._last_active_sql = sql
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [self._row_to_record(r) for r in rows]

    # -- diagnostic reads (all statuses) -------------------------------------

    def get_by_id(self, memory_id: str) -> Optional[Record]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memories WHERE id = ?", (memory_id,)
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_all(self, user_id: str) -> list[Record]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE user_id = ? ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
        return [self._row_to_record(r) for r in rows]
