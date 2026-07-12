"""Pluggable embedding providers.

The provider is an injectable dependency on ``Memzia`` so that:

* production uses ``OpenAIEmbedder`` (text-embedding-3-small by default), and
* the unit test suite injects a deterministic offline fake, guaranteeing no test
  ever reaches the network.

The OpenAI client is constructed lazily on first use, so a ``Memzia`` instance
can be created for keyless commands (``inspect``, structural ``lint``) without an
API key present.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Optional

import numpy as np


class EmbeddingProvider(ABC):
    """Turns text into a vector. Injected into ``Memzia``."""

    @abstractmethod
    def embed(self, text: str) -> np.ndarray:
        """Return the embedding vector for a single string."""

    def embed_batch(self, texts: list[str]) -> list[np.ndarray]:
        """Embed several strings. Override for a provider that batches natively."""
        return [self.embed(t) for t in texts]


class OpenAIEmbedder(EmbeddingProvider):
    """OpenAI embeddings, with a lazily-constructed client."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "text-embedding-3-small",
    ) -> None:
        self._api_key = api_key
        self.model = model
        self._client: Optional[object] = None

    def _get_client(self) -> object:
        if self._client is None:
            api_key = self._api_key or os.environ.get("OPENAI_API_KEY")
            if not api_key:
                raise RuntimeError(
                    "No OpenAI API key available for embeddings. Set OPENAI_API_KEY "
                    "or pass llm_api_key=... to Memzia()."
                )
            from openai import OpenAI

            self._client = OpenAI(api_key=api_key)
        return self._client

    def embed(self, text: str) -> np.ndarray:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: list[str]) -> list[np.ndarray]:
        client = self._get_client()
        response = client.embeddings.create(model=self.model, input=texts)  # type: ignore[attr-defined]
        return [np.asarray(item.embedding, dtype=np.float32) for item in response.data]
