"""The Memzia engine: remember / recall / improve / forget / compose / lint.

Every guarantee in this module traces back to a documented failure in one of the
five memory platforms this project responds to. The load-bearing rules:

* ``recall`` filters ``status = 'active'`` in the SQL query (in the store) AND
  again in Python here — two independent layers, because this is the exact
  boundary where the competitor tools leaked stale/forgotten memory.
* ``forget`` is a direct status mutation with NO LLM in its path — nothing can
  "decide" whether to comply.
* ``improve`` reads only active records (tombstoned records are structurally
  unreachable) and will not create a derived memory unless it synthesises 2+
  distinct source memories — the guard against generic/noisy storage.

A memory record is a plain dict; see ``store.sqlite_store`` for the full schema.
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from . import lint as lint_module
from .classify import Classifier, OpenAIClassifier
from .compose import compose_answer
from .embeddings import EmbeddingProvider, OpenAIEmbedder
from .enrich import Enricher, OpenAIEnricher
from .ledger import (
    REL_EXTENDS,
    REL_UNRELATED,
    STATUS_ACTIVE,
    triggers_supersession,
)
from .store.base import BaseStore, Record
from .store.sqlite_store import SQLiteStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


class Memzia:
    """A self-contained, lifecycle-correct memory engine.

    Args:
        llm_api_key: OpenAI API key. May be ``None`` if injected providers are
            supplied (as in the test suite) or if only keyless commands
            (``inspect``, structural ``lint``) are used; real providers read
            ``OPENAI_API_KEY`` from the environment as a fallback.
        db_path: SQLite ledger path (ignored if ``store`` is supplied).
        llm_model: chat model used for classification, enrichment and compose.
        store: a ``BaseStore`` implementation (defaults to ``SQLiteStore``).
        embedder / classifier / enricher: injectable dependencies. Defaults are
            OpenAI-backed with lazily-constructed clients.
        candidate_limit: how many active neighbours ``remember`` classifies the
            new fact against.
    """

    def __init__(
        self,
        llm_api_key: Optional[str] = None,
        db_path: str = "./memzia.db",
        llm_model: str = "gpt-4o-mini",
        store: Optional[BaseStore] = None,
        embedder: Optional[EmbeddingProvider] = None,
        classifier: Optional[Classifier] = None,
        enricher: Optional[Enricher] = None,
        candidate_limit: int = 5,
    ) -> None:
        self.llm_api_key = llm_api_key
        self.llm_model = llm_model
        self.candidate_limit = candidate_limit
        self.store: BaseStore = store if store is not None else SQLiteStore(db_path)
        self.embedder: EmbeddingProvider = (
            embedder if embedder is not None else OpenAIEmbedder(api_key=llm_api_key)
        )
        self.classifier: Classifier = (
            classifier
            if classifier is not None
            else OpenAIClassifier(api_key=llm_api_key, model=llm_model)
        )
        self.enricher: Enricher = (
            enricher
            if enricher is not None
            else OpenAIEnricher(api_key=llm_api_key, model=llm_model)
        )
        self._chat_client: Optional[object] = None

    # -- remember ------------------------------------------------------------

    def remember(
        self, content: str, user_id: str, session_id: Optional[str] = None
    ) -> dict[str, Any]:
        """Classify ``content`` against active memories, superseding what it replaces.

        Returns a dict: ``{id, status, superseded, relationship, relationships}``.
        """
        embedding = self.embedder.embed(content)
        # subject_tag is left None in v1: candidate selection relies on the
        # embedding neighbourhood over ALL active memories, which is the
        # conservative choice (a wrong subject_tag could hide a contradiction and
        # let a stale memory survive — the precise failure Memzia exists to stop).
        subject_tag: Optional[str] = None
        candidates = self.store.get_active_by_subject(
            user_id, subject_tag, embedding, self.candidate_limit
        )

        new_id = _new_id()
        record: Record = {
            "id": new_id,
            "user_id": user_id,
            "session_id": session_id,
            "content": content,
            "embedding": embedding,
            "subject_tag": subject_tag,
            "status": STATUS_ACTIVE,
            "superseded_by": None,
            "superseded_at": None,
            "tombstoned_at": None,
            "tombstone_reason": None,
            "derived_from": None,
            "created_at": _now(),
        }
        # Store the new active record FIRST so a failure can never leave a
        # candidate pointing (superseded_by) at a record that does not exist.
        self.store.add(record)

        superseded: list[str] = []
        relationships: list[dict[str, str]] = []
        for candidate in candidates:
            relationship = self.classifier.classify_relationship(
                new_content=content, existing_content=candidate["content"]
            )
            relationships.append(
                {"id": candidate["id"], "relationship": relationship}
            )
            if triggers_supersession(relationship):
                self.store.mark_superseded(candidate["id"], superseded_by=new_id)
                superseded.append(candidate["id"])

        return {
            "id": new_id,
            "status": STATUS_ACTIVE,
            "superseded": superseded,
            "relationship": self._headline_relationship(relationships),
            "relationships": relationships,
        }

    @staticmethod
    def _headline_relationship(relationships: list[dict[str, str]]) -> str:
        rels = [r["relationship"] for r in relationships]
        for rel in rels:
            if triggers_supersession(rel):
                return rel
        if REL_EXTENDS in rels:
            return REL_EXTENDS
        return REL_UNRELATED

    # -- recall --------------------------------------------------------------

    def recall(
        self, query: str, user_id: str, top_k: int = 5
    ) -> list[dict[str, Any]]:
        """Return the most relevant ACTIVE memories for ``query``.

        Two independent guarantees that superseded/tombstoned memory never
        appears: the store filters ``status = 'active'`` in SQL, and this method
        filters again in Python before returning.
        """
        embedding = self.embedder.embed(query)
        rows = self.store.query_active(user_id, embedding, top_k)
        # Redundant Python-side guarantee (second layer).
        active_rows = [r for r in rows if r.get("status") == STATUS_ACTIVE]
        return [
            {
                "id": r["id"],
                "content": r["content"],
                "created_at": r["created_at"],
                "score": r.get("score"),
            }
            for r in active_rows
        ]

    # -- improve -------------------------------------------------------------

    def improve(
        self, user_id: str, session_id: Optional[str] = None
    ) -> dict[str, Any]:
        """Batch-enrich active memories: merge redundancies, derive patterns, bridge.

        Never reads a tombstoned record (``get_all_active`` filters at SQL level).
        A derived memory is created ONLY when it synthesises 2+ distinct source
        memories; single-source proposals are rejected and reported.
        """
        active = self.store.get_all_active(user_id, session_id)
        active_by_id = {m["id"]: m for m in active}

        proposal = self.enricher.enrich(active)

        merged: list[dict[str, Any]] = []
        derived: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []

        for synthesis in proposal.syntheses:
            # Guard rule: dedupe, then require 2+ ids that are genuinely in the
            # active batch. Tombstoned/unknown ids cannot satisfy this.
            unique_sources = list(dict.fromkeys(synthesis.source_ids))
            valid_sources = [sid for sid in unique_sources if sid in active_by_id]
            if len(valid_sources) < 2:
                rejected.append(
                    {
                        "content": synthesis.content,
                        "source_ids": synthesis.source_ids,
                        "reason": "guard: a derived memory requires 2+ distinct "
                        "active source memories",
                    }
                )
                continue

            new_id = _new_id()
            self.store.add(
                {
                    "id": new_id,
                    "user_id": user_id,
                    "session_id": session_id,
                    "content": synthesis.content,
                    "embedding": self.embedder.embed(synthesis.content),
                    "subject_tag": None,
                    "status": STATUS_ACTIVE,
                    "superseded_by": None,
                    "superseded_at": None,
                    "tombstoned_at": None,
                    "tombstone_reason": None,
                    "derived_from": valid_sources,
                    "created_at": _now(),
                }
            )
            for sid in valid_sources:
                self.store.mark_superseded(sid, superseded_by=new_id)

            entry = {
                "id": new_id,
                "content": synthesis.content,
                "derived_from": valid_sources,
            }
            (merged if synthesis.kind == "merge" else derived).append(entry)

        bridged: list[str] = []
        if session_id is not None:
            bridged = self.store.promote_session_to_permanent(user_id, session_id)

        return {
            "input_count": len(active),
            "merged": merged,
            "derived": derived,
            "bridged": bridged,
            "rejected": rejected,
        }

    # -- forget --------------------------------------------------------------

    def forget(
        self,
        user_id: str,
        memory_id: Optional[str] = None,
        query: Optional[str] = None,
        reason: str = "user requested",
    ) -> dict[str, Any]:
        """Permanently tombstone a memory. A direct status mutation, no LLM.

        Target it by ``memory_id`` (exact) or by ``query`` (best active match).
        """
        if memory_id is not None:
            target = self.store.get_by_id(memory_id)
            if target is None or target["user_id"] != user_id:
                raise ValueError(
                    f"No memory {memory_id!r} found for user {user_id!r}."
                )
        elif query is not None:
            embedding = self.embedder.embed(query)
            matches = self.store.query_active(user_id, embedding, top_k=1)
            if not matches:
                raise ValueError(
                    f"No active memory matched query {query!r} for user {user_id!r}."
                )
            target = matches[0]
        else:
            raise ValueError("forget() requires either memory_id or query.")

        # Unconditional, structural. There is no LLM call between here and the
        # status mutation that could decline to comply.
        self.store.mark_tombstoned(target["id"], reason)
        return {"id": target["id"], "status": "tombstoned", "reason": reason}

    # -- forget_by_description (LLM-assisted targeting; still mechanical) -----

    def forget_by_description(
        self,
        description: str,
        user_id: str,
        reason: str = "user requested",
        max_candidates: int = 25,
    ) -> dict[str, Any]:
        """Forget the active memory a natural-language description refers to.

        This is the conversational counterpart to :meth:`forget`. The LLM's ONLY
        job here is to choose *which* active record the user means; the deletion
        itself is still the unconditional, mechanical tombstone (it ends in a
        ``forget(memory_id=...)`` call). So the forget guarantee is unchanged —
        no LLM decides *whether* to comply, only *which* record was meant.

        It also fails SAFE: if the request is genuinely ambiguous or nothing
        clearly matches, it forgets NOTHING (``status='no_match'``) rather than
        deleting the wrong memory. That turns a dangerous wrong-deletion into a
        harmless no-op the caller can follow up on by asking the user to clarify.

        Returns ``{status, id, content, reason, candidates_considered}`` where
        ``status`` is ``'tombstoned'`` or ``'no_match'``.
        """
        candidates = self.store.get_all_active(user_id)
        if len(candidates) > max_candidates:
            candidates = self.store.query_active(
                user_id, self.embedder.embed(description), max_candidates
            )
        if not candidates:
            return {
                "status": "no_match",
                "id": None,
                "content": None,
                "reason": "no active memories to forget",
                "candidates_considered": 0,
            }

        index = self._select_forget_target(description, candidates)
        if index is None or index < 0 or index >= len(candidates):
            return {
                "status": "no_match",
                "id": None,
                "content": None,
                "reason": "no confident match — nothing forgotten (ask to clarify)",
                "candidates_considered": len(candidates),
            }

        target = candidates[index]
        # The actual deletion is the mechanical, LLM-free primitive.
        self.forget(user_id=user_id, memory_id=target["id"], reason=reason)
        return {
            "status": "tombstoned",
            "id": target["id"],
            "content": target["content"],
            "reason": reason,
            "candidates_considered": len(candidates),
        }

    def _select_forget_target(
        self, description: str, candidates: list[Record]
    ) -> Optional[int]:
        """Ask the chat model which candidate index the user means, or -1/None."""
        client = self._get_chat_client()
        listing = "\n".join(f"{i}: {c['content']}" for i, c in enumerate(candidates))
        system = (
            "You identify which stored memory a user wants to forget. You are "
            "given the user's request and a numbered list of their current "
            "memories. Reply with ONLY the single index number of the memory the "
            "user is asking to forget. If the request is genuinely ambiguous, or "
            "no memory clearly matches, reply with -1 — do not guess. Note that a "
            'request to stop a practice or preference ("we\'re not doing that '
            'anymore", "how updates should sound") refers to a preference/'
            "directive memory, not to a factual memory."
        )
        user = (
            f"User's request: {description}\n\nMemories:\n{listing}\n\n"
            "Index to forget (or -1):"
        )
        response = client.chat.completions.create(  # type: ignore[attr-defined]
            model=self.llm_model,
            temperature=0,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        raw = response.choices[0].message.content or ""
        match = re.search(r"-?\d+", raw)
        return int(match.group()) if match else None

    # -- compose (optional helper) -------------------------------------------

    def compose(
        self,
        query: str,
        user_id: str,
        recalled: Optional[list[dict[str, Any]]] = None,
    ) -> str:
        """Compose a recency-aware answer from recalled (active-only) memory."""
        if recalled is None:
            recalled = self.recall(query, user_id)
        return compose_answer(
            client=self._get_chat_client(),
            model=self.llm_model,
            query=query,
            recalled=recalled,
        )

    def _get_chat_client(self) -> object:
        if self._chat_client is None:
            api_key = self.llm_api_key or os.environ.get("OPENAI_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "No OpenAI API key available for compose(). Set OPENAI_API_KEY "
                    "or pass llm_api_key=... to Memzia()."
                )
            from openai import OpenAI

            self._chat_client = OpenAI(api_key=api_key)
        return self._chat_client

    # -- lint (read-only diagnostic) -----------------------------------------

    def lint(self, user_id: str) -> dict[str, Any]:
        """Read-only ledger health-check. Never mutates. See ``lint`` module."""
        return lint_module.lint_ledger(
            self.store, user_id, classifier=self.classifier
        )

    # -- inspect (observability helper) --------------------------------------

    def inspect(self, user_id: str) -> list[Record]:
        """Return ALL records for a user, every status. Backs the ``inspect`` CLI."""
        return self.store.list_all(user_id)
