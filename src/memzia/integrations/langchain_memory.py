"""LangChain ``BaseMemory``-compatible adapter.

Wraps a :class:`~memzia.core.Memzia` instance so it drops into a LangChain chain:
each turn is stored through ``remember()`` (so contradictions supersede cleanly),
and prior context is injected through ``recall()`` (active memory only — a
forgotten fact is never re-injected).

This targets ``langchain_core.memory.BaseMemory`` (LangChain 0.3.x). That base
class is marked deprecated by LangChain but remains the compatible interface for
drop-in memory; if a future LangChain removes it, this adapter is the single file
to update. ``langchain-core`` is an OPTIONAL dependency — install it with
``pip install "memzia[langchain]"``. Importing this module without it raises a
clear error.
"""

from __future__ import annotations

from typing import Any, Optional

try:
    from langchain_core.memory import BaseMemory
except ImportError as exc:  # pragma: no cover - exercised only without the extra
    raise ImportError(
        "MemziaMemory requires langchain-core. Install it with:\n"
        '    pip install "memzia[langchain]"'
    ) from exc

from ..core import Memzia


class MemziaMemory(BaseMemory):
    """A LangChain memory backed by Memzia's lifecycle-correct ledger."""

    memzia: Memzia
    user_id: str
    session_id: Optional[str] = None
    memory_key: str = "history"
    input_key: Optional[str] = None
    top_k: int = 5

    @property
    def memory_variables(self) -> list[str]:
        return [self.memory_key]

    def _resolve_input(self, inputs: dict[str, Any]) -> str:
        if self.input_key is not None:
            return str(inputs[self.input_key])
        if len(inputs) == 1:
            return str(next(iter(inputs.values())))
        if "input" in inputs:
            return str(inputs["input"])
        raise ValueError(
            "MemziaMemory could not determine the input key; set input_key "
            f"explicitly. Got keys: {list(inputs)}"
        )

    def load_memory_variables(self, inputs: dict[str, Any]) -> dict[str, Any]:
        """Recall active memories relevant to the current input, as text context."""
        query = self._resolve_input(inputs)
        recalled = self.memzia.recall(query, user_id=self.user_id, top_k=self.top_k)
        context = "\n".join(item["content"] for item in recalled)
        return {self.memory_key: context}

    def save_context(
        self, inputs: dict[str, Any], outputs: dict[str, str]
    ) -> None:
        """Store the human turn so future recalls see it (and supersede as needed)."""
        content = self._resolve_input(inputs)
        self.memzia.remember(
            content, user_id=self.user_id, session_id=self.session_id
        )

    def clear(self) -> None:
        """No-op by design.

        Memzia never bulk-deletes memory: forgetting is an explicit, audited
        ``forget()`` per fact, so a chain-level ``clear()`` intentionally does
        nothing rather than silently tombstoning a user's whole ledger.
        """
        return None
