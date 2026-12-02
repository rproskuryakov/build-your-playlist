from functools import lru_cache
from typing import Protocol

from .config import settings


class Embedder(Protocol):
    def embed_query(self, text: str) -> list[float]: ...
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...


class FastEmbedEmbedder:
    """Local ONNX embeddings (no API key). Downloads the model on first use."""

    def __init__(self, model_name: str):
        from fastembed import TextEmbedding

        self.model = TextEmbedding(model_name)

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self.model.query_embed(text))).tolist()

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self.model.embed(texts)]


@lru_cache
def get_embedder() -> Embedder:
    return FastEmbedEmbedder(settings.embedding_model)


def track_document(title: str, artist: str, genres: list[str]) -> str:
    """The text that represents a track in the embedding space."""
    return f"{title} by {artist}. Genres: {', '.join(genres)}"
