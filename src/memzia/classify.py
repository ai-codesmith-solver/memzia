"""Relationship classification for ``remember()``.

Exactly one LLM call per candidate comparison. Each call compares the NEW piece
of information against ONE existing active memory and returns exactly one of:

    contradicts | updates | extends | unrelated

``contradicts`` and ``updates`` are treated identically for the supersession
action; the distinction is retained only for observability (``memzia inspect``).

The classifier is an injectable dependency on ``Memzia``. Production uses
``OpenAIClassifier``; the unit test suite injects a deterministic offline fake,
so no test ever reaches a real API — the single most important property of the
test suite per the project spec.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Optional

from .ledger import (
    REL_UNRELATED,
    VALID_RELATIONSHIPS,
)

_SYSTEM_PROMPT = (
    "You are comparing a NEW piece of information against an EXISTING stored "
    "memory for the same user. Classify the relationship as exactly one of:\n"
    '- "contradicts": the new information directly conflicts with the existing '
    "memory (e.g. a preference or fact changed)\n"
    '- "updates": the new information supersedes the existing one with more '
    "current/correct detail\n"
    '- "extends": the new information adds detail without invalidating the '
    "existing memory\n"
    '- "unrelated": the new information has no meaningful relationship to the '
    "existing memory\n"
    "Respond with only the single classification word."
)

_USER_TEMPLATE = "EXISTING MEMORY: {existing}\nNEW INFORMATION: {new}"


def _coerce_relationship(raw: str) -> str:
    """Map a raw model response to a valid relationship, defaulting to unrelated.

    Conservative by design: an unrecognised response never causes a spurious
    supersession — it falls through to ``unrelated``.
    """
    token = raw.strip().strip(".").strip('"').strip("'").lower()
    for rel in VALID_RELATIONSHIPS:
        if token == rel or token.startswith(rel):
            return rel
    return REL_UNRELATED


class Classifier(ABC):
    """Classifies the relationship between a new fact and one existing memory."""

    @abstractmethod
    def classify_relationship(self, new_content: str, existing_content: str) -> str:
        """Return one of contradicts/updates/extends/unrelated."""


class OpenAIClassifier(Classifier):
    """OpenAI-backed classifier with a lazily-constructed client."""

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
                    "No OpenAI API key available for classification. Set "
                    "OPENAI_API_KEY or pass llm_api_key=... to Memzia()."
                )
            from openai import OpenAI

            self._client = OpenAI(api_key=api_key)
        return self._client

    def classify_relationship(self, new_content: str, existing_content: str) -> str:
        client = self._get_client()
        response = client.chat.completions.create(  # type: ignore[attr-defined]
            model=self.model,
            temperature=0,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": _USER_TEMPLATE.format(
                        existing=existing_content, new=new_content
                    ),
                },
            ],
        )
        raw = response.choices[0].message.content or ""
        return _coerce_relationship(raw)
