"""Text embeddings from Gemini (gemini-embedding-2 by default).

gemini-embedding-2 takes no task_type parameter: the task is written into the text
(https://aistudio.google.com/docs/embeddings#task-types-embeddings-2). Search prompts
are embedded as "task: search result | query: ..." and tracks as "title: ... | text: ...",
which is the asymmetric-retrieval pair; mixing in other formats degrades results.

Vectors are requested at settings.embedding_dim dimensions, which must match the
`vector(...)` column in db/migrations/0002_tracks.sql. gemini-embedding-2 normalizes
reduced-size vectors itself. Changing the model or the dimension means re-embedding
every track: `UPDATE tracks SET embedding = NULL`, then `python -m app.index_tracks`.
"""

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Protocol

import httpx

from .config import settings

log = logging.getLogger(__name__)

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"
MAX_BATCH = 100  # texts per batchEmbedContents request
CONCURRENCY = 8  # requests in flight while embedding documents in bulk
RETRY_STATUSES = {429, 500, 503}


class Embedder(Protocol):
    def embed_query(self, text: str) -> list[float]: ...
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...


class GeminiEmbedder:
    def __init__(self, model: str, api_key: str, dim: int, client: httpx.Client | None = None):
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        self.model, self.api_key, self.dim = model, api_key, dim
        self.client = client or httpx.Client(timeout=60)

    def embed_query(self, text: str) -> list[float]:
        """A search prompt. Fails fast (one retry): a request is waiting on it."""
        return self._embed_batch([query_text(text)], max_attempts=2)[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Texts already in document format (see track_document), in input order.

        Waits out rate limits, so a bulk run slows down rather than fails.
        """
        batches = [texts[i : i + MAX_BATCH] for i in range(0, len(texts), MAX_BATCH)]
        with ThreadPoolExecutor(CONCURRENCY) as pool:
            results = pool.map(lambda batch: self._embed_batch(batch, max_attempts=20), batches)
            return [vector for batch in results for vector in batch]

    def _embed_batch(self, texts: list[str], max_attempts: int) -> list[list[float]]:
        body = {
            "requests": [
                {
                    "model": f"models/{self.model}",
                    "content": {"parts": [{"text": text}]},
                    "output_dimensionality": self.dim,
                }
                for text in texts
            ]
        }
        for attempt in range(1, max_attempts + 1):
            response = self.client.post(
                API_URL.format(model=self.model), headers={"x-goog-api-key": self.api_key}, json=body
            )
            if response.status_code not in RETRY_STATUSES or attempt == max_attempts:
                break
            delay = retry_delay_s(response, attempt)
            log.info("Gemini embeddings answered %s; retrying in %.0fs", response.status_code, delay)
            time.sleep(delay)
        response.raise_for_status()
        vectors = [e["values"] for e in response.json()["embeddings"]]
        if len(vectors) != len(texts):
            raise ValueError(f"asked for {len(texts)} embeddings, got {len(vectors)}")
        return vectors


def retry_delay_s(response: httpx.Response, attempt: int) -> float:
    """The wait the API asks for ("retryDelay": "15s"), else exponential backoff."""
    match = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', response.text)
    return float(match.group(1)) + 1 if match else min(2.0**attempt, 60.0)


@lru_cache
def get_embedder() -> Embedder:
    return GeminiEmbedder(settings.gemini_embedding_model, settings.gemini_api_key, settings.embedding_dim)


def query_text(prompt: str) -> str:
    return f"task: search result | query: {prompt}"


def track_document(title: str, artist: str, genres: list[str]) -> str:
    """The text that represents a track in the embedding space."""
    return f"title: {title} | text: {title} by {artist}. Genres: {', '.join(genres)}"
