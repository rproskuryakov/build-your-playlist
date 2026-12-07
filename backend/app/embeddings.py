from functools import lru_cache
from typing import Protocol

from .config import settings

PARALLEL_MIN = 1024  # below this, starting worker processes costs more than it saves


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
        # Batches are padded to their longest text, so embed in length order (about a third
        # faster), and spread large inputs over all cores. Results come back in input order.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        parallel = 0 if len(texts) >= PARALLEL_MIN else None
        vectors = self.model.embed([texts[i] for i in order], batch_size=64, parallel=parallel)
        out: list[list[float]] = [[] for _ in texts]
        for i, v in zip(order, vectors, strict=True):
            out[i] = v.tolist()
        return out


@lru_cache
def get_embedder() -> Embedder:
    return FastEmbedEmbedder(settings.embedding_model)


def track_document(title: str, artist: str, genres: list[str]) -> str:
    """The text that represents a track in the embedding space."""
    return f"{title} by {artist}. Genres: {', '.join(genres)}"
