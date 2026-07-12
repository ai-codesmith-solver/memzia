"""Abstract storage interface for the Memzia ledger.

Every backend (SQLite in v1; Postgres, Pinecone, etc. later) implements this
interface. The methods are split deliberately into two groups:

* **Retrieval that returns memory to a caller** (``get_active_by_subject``,
  ``query_active``, ``get_all_active``) MUST filter to ``status = 'active'`` in
  the storage query itself. This is the exact boundary where the five competitor
  tools researched for this project leaked stale or forgotten memory back into
  responses. It is a hard invariant, not an optimisation — see ``sqlite_store``.

* **Diagnostic / lifecycle methods** (``get_by_id``, ``list_all``) intentionally
  return records of every status, because ``inspect`` and ``lint`` need to see
  superseded and tombstoned records to do their job.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional

import numpy as np

# A memory record is passed around as a plain dict. See the module docstring in
# ``core`` and the schema in ``sqlite_store`` for the exact keys.
Record = dict[str, Any]


class BaseStore(ABC):
    """Abstract ledger store. All active-returning queries filter in the query."""

    @abstractmethod
    def add(self, record: Record) -> str:
        """Insert a new record. Returns the record id."""

    @abstractmethod
    def get_active_by_subject(
        self,
        user_id: str,
        subject_tag: Optional[str],
        embedding: np.ndarray,
        limit: int,
    ) -> list[Record]:
        """Return active supersession candidates for ``remember()``.

        Filters ``status = 'active'`` (and ``subject_tag`` when provided) in the
        query, then ranks the survivors by vector similarity to ``embedding``.
        """

    @abstractmethod
    def query_active(
        self, user_id: str, embedding: np.ndarray, top_k: int
    ) -> list[Record]:
        """Return the ``top_k`` active records for ``user_id`` ranked by similarity.

        Filters ``status = 'active'`` in the query itself.
        """

    @abstractmethod
    def get_all_active(
        self, user_id: str, session_id: Optional[str] = None
    ) -> list[Record]:
        """Return every active record for ``user_id`` (optionally session-scoped).

        Used by ``improve()`` to assemble its enrichment batch. Because it filters
        ``status = 'active'`` in the query, a tombstoned record can never enter
        the enrichment input set.
        """

    @abstractmethod
    def mark_superseded(self, memory_id: str, superseded_by: str) -> None:
        """Transition a record ``active -> superseded``, recording the replacement."""

    @abstractmethod
    def mark_tombstoned(self, memory_id: str, reason: str) -> None:
        """Transition a record to ``tombstoned`` (the forget guarantee)."""

    @abstractmethod
    def promote_session_to_permanent(self, user_id: str, session_id: str) -> list[str]:
        """Bridge active session-scoped memories into permanent scope.

        Sets ``session_id = NULL`` for active records matching ``user_id`` and
        ``session_id``. Returns the ids that were promoted.
        """

    @abstractmethod
    def get_by_id(self, memory_id: str) -> Optional[Record]:
        """Return a single record of any status, or ``None`` if it does not exist."""

    @abstractmethod
    def list_all(self, user_id: str) -> list[Record]:
        """Return ALL records for ``user_id`` regardless of status.

        Used by ``inspect`` and ``lint`` — never by a recall path.
        """
