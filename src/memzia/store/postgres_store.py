"""PostgreSQL + pgvector ledger store — an additive, drop-in ``BaseStore``.

This is the first alternate backend beyond ``SQLiteStore``, added specifically
for concurrent, multi-process, production deployments: a connection **pool**
(not a single lock-guarded connection) means multiple threads/processes can
read and write the ledger at once, which SQLite's single-writer model cannot
offer. Everything else about the contract is identical to ``SQLiteStore`` —
same schema shape, same status vocabulary, same critical invariant.

Setup (one-time, on the target database):

    CREATE EXTENSION IF NOT EXISTS vector;

``PostgresStore`` will also attempt this itself on first connect and raise a
clear error if it lacks permission to do so.

Optional dependency — install with:

    pip install "memzia[postgres]"

CRITICAL INVARIANT (same as ``sqlite_store``): every method that returns memory
to a caller (``get_active_by_subject``, ``query_active``, ``get_all_active``)
puts ``status = 'active'`` in the SQL itself. There is no Python-side status
filter here — the redundant guarantee lives in ``core.recall()``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np

from ..ledger import STATUS_ACTIVE
from .base import BaseStore, Record

try:
    import psycopg
    from pgvector import Vector
    from pgvector.psycopg import register_vector
    from psycopg.rows import dict_row
    from psycopg.types.json import Jsonb
    from psycopg_pool import ConnectionPool
except ImportError as exc:  # pragma: no cover - exercised only without the extra
    raise ImportError(
        "PostgresStore requires the postgres extra. Install it with:\n"
        '    pip install "memzia[postgres]"'
    ) from exc

_DEFAULT_EMBEDDING_DIM = 1536  # matches OpenAI text-embedding-3-small


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso(value: Any) -> Optional[str]:
    """Normalise a Postgres timestamptz (datetime) to the same ISO string
    format ``SQLiteStore`` uses, so records are interchangeable across backends.
    """
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    return str(value)


def _to_ndarray(value: Any) -> np.ndarray:
    """pgvector returns a ``Vector`` wrapper, not a bare ndarray, on read."""
    if isinstance(value, np.ndarray):
        return value.astype(np.float32, copy=False)
    if hasattr(value, "to_list"):
        return np.asarray(value.to_list(), dtype=np.float32)
    return np.asarray(value, dtype=np.float32)


class PostgresStore(BaseStore):
    """SQL-invariant-preserving ledger store backed by Postgres + pgvector.

    Args:
        dsn: a libpq connection string / URL, e.g.
            ``postgresql://user:pass@host/dbname?sslmode=require``.
        embedding_dim: must match the embedder's output dimension. Fixed at
            table-creation time (pgvector requires a fixed vector width).
        min_size / max_size: connection pool bounds.
    """

    def __init__(
        self,
        dsn: str,
        embedding_dim: int = _DEFAULT_EMBEDDING_DIM,
        min_size: int = 1,
        max_size: int = 10,
    ) -> None:
        self.dsn = dsn
        self.embedding_dim = embedding_dim
        self._last_active_sql: str = ""
        self._pool: ConnectionPool = ConnectionPool(
            dsn,
            configure=self._configure_connection,
            min_size=min_size,
            max_size=max_size,
            open=True,
        )
        self._ensure_schema()

    @staticmethod
    def _configure_connection(conn: psycopg.Connection[Any]) -> None:
        conn.autocommit = True
        register_vector(conn)

    def _ensure_schema(self) -> None:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
                if cur.fetchone() is None:
                    try:
                        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
                    except Exception as exc:
                        raise RuntimeError(
                            "The pgvector extension is not installed on this "
                            "database and PostgresStore could not create it "
                            "(insufficient privilege?). Run this once, as a "
                            "database admin:\n"
                            "    CREATE EXTENSION IF NOT EXISTS vector;"
                        ) from exc
                cur.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS memories (
                        id               TEXT PRIMARY KEY,
                        user_id          TEXT NOT NULL,
                        session_id       TEXT,
                        content          TEXT NOT NULL,
                        embedding        VECTOR({self.embedding_dim}) NOT NULL,
                        subject_tag      TEXT,
                        status           TEXT NOT NULL,
                        superseded_by    TEXT,
                        superseded_at    TIMESTAMPTZ,
                        tombstoned_at    TIMESTAMPTZ,
                        tombstone_reason TEXT,
                        derived_from     JSONB,
                        created_at       TIMESTAMPTZ NOT NULL
                    )
                    """
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_memories_user_status "
                    "ON memories (user_id, status)"
                )

    # -- lifecycle -------------------------------------------------------

    def close(self) -> None:
        self._pool.close()

    def __enter__(self) -> PostgresStore:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- row helpers -------------------------------------------------------

    @staticmethod
    def _row_to_record(row: dict[str, Any]) -> Record:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "session_id": row["session_id"],
            "content": row["content"],
            "embedding": _to_ndarray(row["embedding"]),
            "subject_tag": row["subject_tag"],
            "status": row["status"],
            "superseded_by": row["superseded_by"],
            "superseded_at": _iso(row["superseded_at"]),
            "tombstoned_at": _iso(row["tombstoned_at"]),
            "tombstone_reason": row["tombstone_reason"],
            "derived_from": row["derived_from"],
            "created_at": _iso(row["created_at"]),
        }

    # -- writes -------------------------------------------------------------

    def add(self, record: Record) -> str:
        derived_from = record.get("derived_from")
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO memories (
                        id, user_id, session_id, content, embedding, subject_tag,
                        status, superseded_by, superseded_at, tombstoned_at,
                        tombstone_reason, derived_from, created_at
                    ) VALUES (
                        %(id)s, %(user_id)s, %(session_id)s, %(content)s,
                        %(embedding)s, %(subject_tag)s, %(status)s,
                        %(superseded_by)s, %(superseded_at)s::timestamptz,
                        %(tombstoned_at)s::timestamptz, %(tombstone_reason)s,
                        %(derived_from)s, %(created_at)s::timestamptz
                    )
                    """,
                    {
                        "id": record["id"],
                        "user_id": record["user_id"],
                        "session_id": record.get("session_id"),
                        "content": record["content"],
                        "embedding": Vector(np.asarray(record["embedding"], dtype=np.float32)),
                        "subject_tag": record.get("subject_tag"),
                        "status": record.get("status", STATUS_ACTIVE),
                        "superseded_by": record.get("superseded_by"),
                        "superseded_at": record.get("superseded_at"),
                        "tombstoned_at": record.get("tombstoned_at"),
                        "tombstone_reason": record.get("tombstone_reason"),
                        "derived_from": Jsonb(derived_from) if derived_from else None,
                        "created_at": record.get("created_at") or _now(),
                    },
                )
        return str(record["id"])

    def mark_superseded(self, memory_id: str, superseded_by: str) -> None:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE memories
                       SET status = 'superseded',
                           superseded_by = %(superseded_by)s,
                           superseded_at = %(now)s::timestamptz
                     WHERE id = %(id)s
                    """,
                    {"superseded_by": superseded_by, "now": _now(), "id": memory_id},
                )

    def mark_tombstoned(self, memory_id: str, reason: str) -> None:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE memories
                       SET status = 'tombstoned',
                           tombstoned_at = %(now)s::timestamptz,
                           tombstone_reason = %(reason)s
                     WHERE id = %(id)s
                    """,
                    {"now": _now(), "reason": reason, "id": memory_id},
                )

    def promote_session_to_permanent(self, user_id: str, session_id: str) -> list[str]:
        with self._pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    """
                    SELECT id FROM memories
                     WHERE user_id = %(user_id)s AND session_id = %(session_id)s
                       AND status = 'active'
                    """,
                    {"user_id": user_id, "session_id": session_id},
                )
                ids = [row["id"] for row in cur.fetchall()]
                if ids:
                    cur.execute(
                        """
                        UPDATE memories
                           SET session_id = NULL
                         WHERE user_id = %(user_id)s AND session_id = %(session_id)s
                           AND status = 'active'
                        """,
                        {"user_id": user_id, "session_id": session_id},
                    )
        return ids

    # -- active-returning reads (SQL-level status filter) --------------------

    def get_active_by_subject(
        self,
        user_id: str,
        subject_tag: Optional[str],
        embedding: np.ndarray,
        limit: int,
    ) -> list[Record]:
        vec = Vector(np.asarray(embedding, dtype=np.float32))
        if subject_tag is None:
            sql = (
                "SELECT *, 1 - (embedding <=> %(vec)s) AS score FROM memories "
                "WHERE user_id = %(user_id)s AND status = 'active' "
                "ORDER BY embedding <=> %(vec)s LIMIT %(limit)s"
            )
            params = {"vec": vec, "user_id": user_id, "limit": limit}
        else:
            sql = (
                "SELECT *, 1 - (embedding <=> %(vec)s) AS score FROM memories "
                "WHERE user_id = %(user_id)s AND status = 'active' "
                "AND subject_tag = %(subject_tag)s "
                "ORDER BY embedding <=> %(vec)s LIMIT %(limit)s"
            )
            params = {
                "vec": vec,
                "user_id": user_id,
                "subject_tag": subject_tag,
                "limit": limit,
            }
        self._last_active_sql = sql
        with self._pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [self._with_score(r) for r in rows]

    def query_active(
        self, user_id: str, embedding: np.ndarray, top_k: int
    ) -> list[Record]:
        vec = Vector(np.asarray(embedding, dtype=np.float32))
        sql = (
            "SELECT *, 1 - (embedding <=> %(vec)s) AS score FROM memories "
            "WHERE user_id = %(user_id)s AND status = 'active' "
            "ORDER BY embedding <=> %(vec)s LIMIT %(limit)s"
        )
        self._last_active_sql = sql
        with self._pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, {"vec": vec, "user_id": user_id, "limit": top_k})
                rows = cur.fetchall()
        return [self._with_score(r) for r in rows]

    def get_all_active(
        self, user_id: str, session_id: Optional[str] = None
    ) -> list[Record]:
        if session_id is None:
            sql = (
                "SELECT * FROM memories "
                "WHERE user_id = %(user_id)s AND status = 'active' "
                "ORDER BY created_at DESC"
            )
            params: dict[str, Any] = {"user_id": user_id}
        else:
            sql = (
                "SELECT * FROM memories "
                "WHERE user_id = %(user_id)s AND status = 'active' "
                "AND session_id = %(session_id)s "
                "ORDER BY created_at DESC"
            )
            params = {"user_id": user_id, "session_id": session_id}
        self._last_active_sql = sql
        with self._pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        return [self._row_to_record(r) for r in rows]

    def _with_score(self, row: dict[str, Any]) -> Record:
        record = self._row_to_record(row)
        record["score"] = float(row["score"])
        return record

    # -- diagnostic reads (all statuses) -------------------------------------

    def get_by_id(self, memory_id: str) -> Optional[Record]:
        with self._pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT * FROM memories WHERE id = %(id)s", {"id": memory_id}
                )
                row = cur.fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_all(self, user_id: str) -> list[Record]:
        with self._pool.connection() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    "SELECT * FROM memories WHERE user_id = %(user_id)s "
                    "ORDER BY created_at ASC",
                    {"user_id": user_id},
                )
                rows = cur.fetchall()
        return [self._row_to_record(r) for r in rows]
