"""Batch enrichment for ``improve()``.

``improve()`` sends a batch of active memories to an LLM that proposes:

* **merges** of redundant memories that say the same thing, and
* **derived** memories that synthesise a higher-level pattern across several
  memories.

Each proposal carries the ``source_ids`` it was built from. The 2+-source GUARD
RULE is NOT enforced here — it is enforced in ``core.improve()`` so that the
guarantee holds no matter what an enricher (real or injected) proposes. This
module only isolates the LLM call and makes it an injectable dependency, exactly
like ``classify.py`` and ``embeddings.py``, so the unit test suite can run fully
offline.
"""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

from .store.base import Record


@dataclass
class Synthesis:
    """A single proposed merge or derived memory."""

    content: str
    source_ids: list[str]
    kind: str = "derived"  # "merge" | "derived" — observability only


@dataclass
class EnrichmentProposal:
    """What an enricher proposes for a batch. Applying the guard is core's job."""

    syntheses: list[Synthesis] = field(default_factory=list)


class Enricher(ABC):
    """Proposes merges/derived memories across a batch. Injected into ``Memzia``."""

    @abstractmethod
    def enrich(self, memories: list[Record]) -> EnrichmentProposal:
        """Return proposed syntheses for the given active-memory batch."""


_SYSTEM_PROMPT = (
    "You are enriching a user's long-term memory. You are given a batch of the "
    "user's currently-active memories, each with an id. Propose two kinds of "
    "improvements as JSON:\n"
    '- "merge": two or more memories that are redundant and say essentially the '
    "same thing, combined into one clean statement.\n"
    '- "derived": a genuinely higher-level fact synthesised from a PATTERN across '
    "MULTIPLE memories — never a restatement of a single memory.\n\n"
    "Hard rule: every proposal MUST list 2 or more source ids in source_ids. If "
    "you cannot find a genuine pattern across multiple memories, return an empty "
    "list. Do not pad the output.\n\n"
    'Respond ONLY with JSON of the form: {"syntheses": [{"content": "...", '
    '"source_ids": ["id1", "id2"], "kind": "merge|derived"}]}'
)


class OpenAIEnricher(Enricher):
    """OpenAI-backed enricher with a lazily-constructed client."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "gpt-4o-mini",
    ) -> None:
        self._api_key = api_key
        self.model = model
        self._client: Optional[object] = None

    def _get_client(self) -> object:
        if self._client is None:
            api_key = self._api_key or os.environ.get("OPENAI_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "No OpenAI API key available for enrichment. Set OPENAI_API_KEY "
                    "or pass llm_api_key=... to Memzia()."
                )
            from openai import OpenAI

            self._client = OpenAI(api_key=api_key)
        return self._client

    def enrich(self, memories: list[Record]) -> EnrichmentProposal:
        if len(memories) < 2:
            # Nothing to synthesise across; skip the call entirely.
            return EnrichmentProposal()
        client = self._get_client()
        listing = "\n".join(f"- id={m['id']}: {m['content']}" for m in memories)
        response = client.chat.completions.create(  # type: ignore[attr-defined]
            model=self.model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": f"MEMORIES:\n{listing}"},
            ],
        )
        raw = response.choices[0].message.content or "{}"
        return self._parse(raw)

    @staticmethod
    def _parse(raw: str) -> EnrichmentProposal:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return EnrichmentProposal()
        syntheses: list[Synthesis] = []
        for item in data.get("syntheses", []):
            content = (item.get("content") or "").strip()
            source_ids = [str(s) for s in item.get("source_ids", [])]
            kind = item.get("kind", "derived")
            if content and source_ids:
                syntheses.append(
                    Synthesis(content=content, source_ids=source_ids, kind=kind)
                )
        return EnrichmentProposal(syntheses=syntheses)
