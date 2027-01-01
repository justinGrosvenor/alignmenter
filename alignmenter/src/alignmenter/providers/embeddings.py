"""Embedding providers."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from ._optional import MissingExtraError, openai_client_class
from .base import EmbeddingProvider, parse_provider_model

if TYPE_CHECKING:
    from openai import OpenAI


def SentenceTransformer(model: str):
    try:
        from sentence_transformers import SentenceTransformer as Transformer
    except ImportError as exc:
        raise MissingExtraError("ml") from exc
    return Transformer(model)


class SentenceTransformerProvider(EmbeddingProvider):
    """Local embedding provider via sentence-transformers."""

    name = "sentence-transformer"

    def __init__(self, model: str = "sentence-transformers/all-MiniLM-L6-v2") -> None:
        self.model_name = model
        self._model = SentenceTransformer(model)

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = self._model.encode(texts, convert_to_numpy=False)
        return [list(map(float, vector)) for vector in vectors]


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """Embedding provider using OpenAI embeddings API."""

    name = "openai"

    def __init__(self, model: str, client: OpenAI | None = None) -> None:
        self.model_name = model
        if client is None:
            OpenAI = openai_client_class()
            client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        self._client = client

    @classmethod
    def from_identifier(cls, identifier: str, client: OpenAI | None = None) -> OpenAIEmbeddingProvider:
        provider, model = parse_provider_model(identifier)
        if provider != cls.name:
            raise ValueError(f"Expected provider 'openai', got '{provider}'.")
        return cls(model=model, client=client)

    def embed(self, texts: list[str]) -> list[list[float]]:
        response = self._client.embeddings.create(model=self.model_name, input=texts)
        return [row.embedding for row in response.data]


class PassthroughEmbeddingProvider(EmbeddingProvider):
    """Fallback provider returning hashed vectors."""

    name = "hashed"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [hashed_vector(text) for text in texts]


def hashed_vector(text: str, buckets: int = 512) -> list[float]:
    from alignmenter.utils import stable_hash

    vector = [0.0] * buckets
    for token in text.split():
        bucket = stable_hash(token, buckets)
        vector[bucket] += 1.0
    norm = sum(value * value for value in vector) ** 0.5
    if norm:
        vector = [value / norm for value in vector]
    return vector


class CachedEmbeddingProvider(EmbeddingProvider):
    """Caches embeddings for repeated text inputs."""

    def __init__(self, base: EmbeddingProvider) -> None:
        self._base = base
        self.name = base.name
        self._cache: dict[str, list[float]] = {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        results: list[list[float]] = []
        missing: list[str] = []

        for text in texts:
            if text in self._cache:
                results.append(self._cache[text])
            else:
                missing.append(text)

        if missing:
            new_vectors = self._base.embed(missing)
            for text, vector in zip(missing, new_vectors, strict=False):
                stored = list(vector)
                self._cache[text] = stored

        return [self._cache[text] for text in texts]


def load_embedding_provider(identifier: str | None) -> EmbeddingProvider:
    if identifier in (None, "", "hashed"):
        provider = PassthroughEmbeddingProvider()
    else:
        provider_name, model = parse_provider_model(identifier)
        if provider_name == "openai":
            provider = OpenAIEmbeddingProvider(model=model)
        elif provider_name == "sentence-transformer":
            name = model or "sentence-transformers/all-MiniLM-L6-v2"
            provider = SentenceTransformerProvider(model=name)
        else:
            raise ValueError(f"Unsupported embedding provider: {identifier}")

    return CachedEmbeddingProvider(provider)
