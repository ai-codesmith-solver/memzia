"""Memzia — a self-contained, lifecycle-correct memory library for AI agents.

The public surface is the :class:`~memzia.core.Memzia` engine plus the extension
points (store and provider abstract bases) that let you swap backends without a
rewrite.
"""

from __future__ import annotations

from .classify import Classifier, OpenAIClassifier
from .core import Memzia
from .embeddings import EmbeddingProvider, OpenAIEmbedder
from .enrich import Enricher, EnrichmentProposal, OpenAIEnricher, Synthesis
from .store.base import BaseStore
from .store.sqlite_store import SQLiteStore

__version__ = "0.1.0"

__all__ = [
    "Memzia",
    "BaseStore",
    "SQLiteStore",
    "EmbeddingProvider",
    "OpenAIEmbedder",
    "Classifier",
    "OpenAIClassifier",
    "Enricher",
    "OpenAIEnricher",
    "EnrichmentProposal",
    "Synthesis",
    "__version__",
]
