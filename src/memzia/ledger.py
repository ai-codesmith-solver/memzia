"""Ledger status model and transition rules.

The ledger is the single source of truth for a memory's lifecycle. A record moves
through exactly these states:

    active  --(remember() sees a contradicting/updating fact)-->  superseded
    active  --(improve() folds it into a derived memory)------->  superseded
    active  --(forget())--------------------------------------->  tombstoned

Once ``tombstoned`` a record is permanently excluded from every retrieval path.
This module is intentionally dependency-free so both the storage layer and the
core engine can import it without any risk of a circular import.
"""

from __future__ import annotations

STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"
STATUS_TOMBSTONED = "tombstoned"

VALID_STATUSES = frozenset({STATUS_ACTIVE, STATUS_SUPERSEDED, STATUS_TOMBSTONED})

# Relationship classifications produced by classify.py. ``contradicts`` and
# ``updates`` both trigger supersession; the distinction is retained only for
# observability (visible via ``memzia inspect``).
REL_CONTRADICTS = "contradicts"
REL_UPDATES = "updates"
REL_EXTENDS = "extends"
REL_UNRELATED = "unrelated"

VALID_RELATIONSHIPS = frozenset(
    {REL_CONTRADICTS, REL_UPDATES, REL_EXTENDS, REL_UNRELATED}
)

# The relationships that cause the prior record to be marked ``superseded``.
SUPERSEDING_RELATIONSHIPS = frozenset({REL_CONTRADICTS, REL_UPDATES})


def is_valid_status(status: str) -> bool:
    """Return ``True`` if ``status`` is a recognised ledger status."""
    return status in VALID_STATUSES


def is_valid_relationship(relationship: str) -> bool:
    """Return ``True`` if ``relationship`` is a recognised classification."""
    return relationship in VALID_RELATIONSHIPS


def triggers_supersession(relationship: str) -> bool:
    """Return ``True`` if this relationship should supersede the prior record."""
    return relationship in SUPERSEDING_RELATIONSHIPS
