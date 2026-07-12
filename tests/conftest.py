"""Shared fixtures and offline fakes for the unit suite.

No test in ``tests/`` may reach a real LLM API. This is enforced two ways:

1. Every ``Memzia`` built here is injected with a deterministic ``FakeEmbedder``,
   ``FakeClassifier`` and ``FakeEnricher`` — no OpenAI call is ever made.
2. The autouse ``_no_network`` fixture unsets ``OPENAI_API_KEY`` and replaces
   ``openai.OpenAI`` with a function that raises, so if any code path ever tried
   to construct a real client the test would fail loudly instead of silently
   hitting the network.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

import numpy as np
import pytest

from memzia import Memzia
from memzia.classify import Classifier
from memzia.embeddings import EmbeddingProvider
from memzia.enrich import Enricher, EnrichmentProposal
from memzia.store.sqlite_store import SQLiteStore

_DIM = 64


def _stable_hash(token: str) -> int:
    """Deterministic string hash (builtin hash() is salted per process)."""
    h = 0
    for ch in token:
        h = (h * 131 + ord(ch)) & 0xFFFFFFFF
    return h


class FakeEmbedder(EmbeddingProvider):
    """Deterministic offline embedder: hashed bag-of-words into a fixed vector."""

    def embed(self, text: str) -> np.ndarray:
        vec = np.zeros(_DIM, dtype=np.float32)
        for token in text.lower().split():
            vec[_stable_hash(token) % _DIM] += 1.0
        return vec


class FakeClassifier(Classifier):
    """Classifier driven by an injected rule; records every call it receives."""

    def __init__(self, rule: Optional[Callable[[str, str], str]] = None) -> None:
        self.rule = rule or (lambda new, existing: "unrelated")
        self.calls: list[tuple[str, str]] = []

    def classify_relationship(self, new_content: str, existing_content: str) -> str:
        self.calls.append((new_content, existing_content))
        return self.rule(new_content, existing_content)


class RaisingClassifier(Classifier):
    """Fails if ever called — used to prove forget() has no classification step."""

    def classify_relationship(self, new_content: str, existing_content: str) -> str:
        raise AssertionError("classifier must not be called in this path")


class FakeEnricher(Enricher):
    """Enricher driven by an injected proposal fn; records the batches it sees."""

    def __init__(
        self,
        proposal_fn: Optional[Callable[[list[dict[str, Any]]], EnrichmentProposal]] = None,
    ) -> None:
        self.proposal_fn = proposal_fn
        self.seen_batches: list[list[dict[str, Any]]] = []

    def enrich(self, memories: list[dict[str, Any]]) -> EnrichmentProposal:
        self.seen_batches.append(memories)
        if self.proposal_fn is None:
            return EnrichmentProposal()
        return self.proposal_fn(memories)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    import openai

    def _boom(*args: object, **kwargs: object) -> object:
        raise RuntimeError(
            "A real OpenAI client was constructed during a unit test — "
            "tests must run fully offline."
        )

    monkeypatch.setattr(openai, "OpenAI", _boom)


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def make_memzia(fake_embedder: FakeEmbedder):  # type: ignore[no-untyped-def]
    """Factory: build a Memzia backed by an in-memory store and offline fakes."""
    stores: list[SQLiteStore] = []

    def _make(
        classifier: Optional[Classifier] = None,
        enricher: Optional[Enricher] = None,
    ) -> Memzia:
        store = SQLiteStore(":memory:")
        stores.append(store)
        return Memzia(
            store=store,
            embedder=fake_embedder,
            classifier=classifier if classifier is not None else FakeClassifier(),
            enricher=enricher if enricher is not None else FakeEnricher(),
        )

    yield _make
    for store in stores:
        store.close()


@pytest.fixture
def store() -> SQLiteStore:  # type: ignore[misc]
    s = SQLiteStore(":memory:")
    try:
        yield s
    finally:
        s.close()
