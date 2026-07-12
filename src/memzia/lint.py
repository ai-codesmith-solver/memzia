"""Read-only ledger health-check.

``lint_ledger`` audits a user's ledger for three classes of problem and NEVER
mutates anything. It is Memzia holding itself to the same scrutiny it applied to
the five competitor tools:

1. **Orphaned supersession** — a ``superseded`` record whose ``superseded_by``
   is missing, dangling, or points at a record that is not itself ``active``
   (i.e. the chain does not resolve to the current active replacement).
2. **Stale-looking active pairs** — pairs of currently-active memories that look
   like they should have superseded one another but were never compared directly
   by ``remember()``'s one-at-a-time check. Reporting only; needs a classifier.
3. **Tombstone-guarantee violations** — any ``derived_from`` reference to a
   ``tombstoned`` record. This is a correctness violation of the forget
   guarantee itself and is treated as a HARD failure, never a warning.

An empty result on all three keys means the ledger is clean.
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Optional

from .classify import Classifier
from .ledger import (
    STATUS_ACTIVE,
    STATUS_SUPERSEDED,
    STATUS_TOMBSTONED,
    triggers_supersession,
)
from .store.base import BaseStore

# Cap the O(n^2) stale-pair comparison so lint cannot melt down on a huge ledger;
# above this many active memories the check is skipped with a note.
_STALE_PAIR_ACTIVE_CAP = 60


def lint_ledger(
    store: BaseStore,
    user_id: str,
    classifier: Optional[Classifier] = None,
) -> dict[str, Any]:
    """Audit ``user_id``'s ledger. Read-only; returns findings, mutates nothing."""
    records = store.list_all(user_id)
    by_id = {r["id"]: r for r in records}

    orphans = _find_orphans(records, by_id)
    tombstone_violations = _find_tombstone_violations(records, by_id)
    stale_pairs_found, notes = _find_stale_pairs(records, classifier)

    return {
        "user_id": user_id,
        "orphans": orphans,
        "stale_pairs_found": stale_pairs_found,
        "tombstone_violations": tombstone_violations,
        "notes": notes,
        "clean": not orphans and not tombstone_violations and not stale_pairs_found,
    }


def _find_orphans(
    records: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    orphans: list[dict[str, Any]] = []
    for record in records:
        if record["status"] != "superseded":
            continue
        target_id = record.get("superseded_by")
        if not target_id:
            orphans.append(
                {
                    "id": record["id"],
                    "superseded_by": None,
                    "reason": "superseded record has no superseded_by pointer",
                }
            )
            continue
        target = by_id.get(target_id)
        if target is None:
            orphans.append(
                {
                    "id": record["id"],
                    "superseded_by": target_id,
                    "reason": "superseded_by points to a non-existent record",
                }
            )
        elif target["status"] == STATUS_SUPERSEDED:
            # Multi-hop chain: A -> B -> C. A should point at the current active
            # tip (C), not at an intermediate superseded record (B). A target that
            # is TOMBSTONED is NOT flagged: "updated, then the replacement was
            # later forgotten" is a legitimate terminal state, not a broken chain.
            orphans.append(
                {
                    "id": record["id"],
                    "superseded_by": target_id,
                    "reason": (
                        "superseded_by points to another superseded record — "
                        "chain longer than one hop; should point to the current "
                        "active replacement"
                    ),
                }
            )
    return orphans


def _find_tombstone_violations(
    records: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for record in records:
        derived_from = record.get("derived_from") or []
        for source_id in derived_from:
            source = by_id.get(source_id)
            if source is not None and source["status"] == STATUS_TOMBSTONED:
                violations.append(
                    {
                        "id": record["id"],
                        "derived_from_id": source_id,
                        "reason": (
                            "derived memory references a TOMBSTONED source — "
                            "forget-guarantee violation"
                        ),
                    }
                )
    return violations


def _find_stale_pairs(
    records: list[dict[str, Any]], classifier: Optional[Classifier]
) -> tuple[list[dict[str, Any]], list[str]]:
    notes: list[str] = []
    if classifier is None:
        notes.append("stale-pair check skipped: no classifier available")
        return [], notes

    active = [r for r in records if r["status"] == STATUS_ACTIVE]
    if len(active) > _STALE_PAIR_ACTIVE_CAP:
        notes.append(
            f"stale-pair check skipped: {len(active)} active memories exceeds "
            f"cap of {_STALE_PAIR_ACTIVE_CAP}"
        )
        return [], notes

    stale: list[dict[str, Any]] = []
    for a, b in combinations(active, 2):
        relationship = classifier.classify_relationship(
            new_content=b["content"], existing_content=a["content"]
        )
        if triggers_supersession(relationship):
            stale.append(
                {
                    "a_id": a["id"],
                    "b_id": b["id"],
                    "relationship": relationship,
                    "a_content": a["content"],
                    "b_content": b["content"],
                }
            )
    return stale, notes
