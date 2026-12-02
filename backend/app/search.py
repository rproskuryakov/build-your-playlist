"""Hybrid track search: pgvector cosine similarity + Postgres full-text, fused with RRF."""

import re

import numpy as np
from psycopg import Connection

from .embeddings import Embedder

RRF_K = 60  # reciprocal-rank-fusion constant; 60 is the usual default
CANDIDATES = 50  # how many hits each of the two searches contributes

HYBRID_SQL = """
WITH semantic AS (
    SELECT id, row_number() OVER (ORDER BY embedding <=> %(embedding)s) AS rank
    FROM tracks
    WHERE embedding IS NOT NULL
    ORDER BY embedding <=> %(embedding)s
    LIMIT %(candidates)s
),
lexical AS (
    SELECT t.id, row_number() OVER (ORDER BY ts_rank_cd(t.search_tsv, q.query) DESC) AS rank
    FROM tracks t, to_tsquery('english', %(tsquery)s) AS q(query)
    WHERE %(tsquery)s <> '' AND t.search_tsv @@ q.query
    ORDER BY ts_rank_cd(t.search_tsv, q.query) DESC
    LIMIT %(candidates)s
)
SELECT t.spotify_id, t.title, t.artist, t.genres, t.preview_url,
       coalesce(1.0 / (%(k)s + semantic.rank), 0) + coalesce(1.0 / (%(k)s + lexical.rank), 0) AS score
FROM semantic
FULL OUTER JOIN lexical USING (id)
JOIN tracks t ON t.id = coalesce(semantic.id, lexical.id)
ORDER BY score DESC, t.popularity DESC NULLS LAST
LIMIT %(limit)s
"""


def build_tsquery(text: str) -> str:
    """OR together the words of a free-text prompt (a natural-language prompt rarely matches as AND)."""
    words = dict.fromkeys(re.findall(r"[a-z0-9]+", text.lower()))
    return " | ".join(words)


def search_tracks(conn: Connection, embedder: Embedder, prompt: str, limit: int = 30) -> list[dict]:
    params = {
        "embedding": np.asarray(embedder.embed_query(prompt), dtype=np.float32),
        "tsquery": build_tsquery(prompt),
        "candidates": CANDIDATES,
        "k": RRF_K,
        "limit": limit,
    }
    return conn.execute(HYBRID_SQL, params).fetchall()
