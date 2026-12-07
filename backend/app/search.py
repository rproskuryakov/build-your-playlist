"""Track search.

- `search_by_criteria`: tracks by the artists who best fit the genres a parsed prompt
  resolved to, or whom it named, at most PER_ARTIST tracks each.
- `search_tracks`: Postgres full-text search on the raw prompt, alone or fused with
  pgvector cosine similarity (RRF). The fallback when the prompt cannot be parsed.
"""

import logging
import re

import httpx
import numpy as np
from psycopg import Connection

from .embeddings import Embedder
from .matching import ArtistMatch, match_artists, match_genres
from .prompt_parser import PromptCriteria

PER_ARTIST = 2  # most tracks one artist contributes to a playlist
NAMED_ARTIST_BONUS = 2.0  # on top of genre fit, for tracks by an artist the prompt named
ARTIST_GENRE_WEIGHT = 0.5  # a genre known only from a named artist counts this much

CRITERIA_SQL = """
WITH wanted(genre, weight) AS (
    SELECT * FROM unnest(%(genres)s::text[], %(weights)s::float8[])
),
-- Every track of an artist carries the artist's genres, so score the few thousand
-- artists rather than the million tracks, then sample tracks of the best ones.
artists AS (
    SELECT a.spotify_id,
           (SELECT coalesce(sum(w.weight), 0) FROM wanted w WHERE w.genre = ANY(a.genres))
           + CASE WHEN a.spotify_id = ANY(%(artist_ids)s::text[]) THEN %(bonus)s ELSE 0 END
           AS score
    FROM track_artists a
    WHERE a.genres && %(genres)s::text[] OR a.spotify_id = ANY(%(artist_ids)s::text[])
    ORDER BY score DESC, random()
    LIMIT %(limit)s
)
SELECT t.spotify_id, t.title, t.artist, t.genres, t.preview_url, a.score
FROM artists a
CROSS JOIN LATERAL (
    SELECT * FROM tracks t
    WHERE t.artist_spotify_id = a.spotify_id
    ORDER BY t.preview_url IS NULL, random()
    LIMIT %(per_artist)s
) t
ORDER BY a.score DESC, random()
LIMIT %(limit)s
"""

log = logging.getLogger(__name__)

RRF_K = 60  # reciprocal-rank-fusion constant; 60 is the usual default
CANDIDATES = 50  # how many hits each of the two searches contributes

LEXICAL_SQL = """
SELECT t.spotify_id, t.title, t.artist, t.genres, t.preview_url, ts_rank_cd(t.search_tsv, q.query) AS score
FROM tracks t, to_tsquery('english', %(tsquery)s) AS q(query)
WHERE %(tsquery)s <> '' AND t.search_tsv @@ q.query
ORDER BY score DESC, t.popularity DESC NULLS LAST
LIMIT %(limit)s
"""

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


def genre_weights(genres: list[str], artists: list[ArtistMatch]) -> dict[str, float]:
    """How much each genre counts towards a track's score.

    The prompt's genres come most fitting first, so they weigh 1, 0.8, 0.67, ...
    Genres known only from a named artist weigh ARTIST_GENRE_WEIGHT.
    """
    weights = {g: 1 / (1 + 0.25 * i) for i, g in enumerate(genres)}
    for artist in artists:
        for g in artist.genres:
            weights.setdefault(g, ARTIST_GENRE_WEIGHT)
    return weights


def search_by_criteria(
    conn: Connection, genres: list[str], artists: list[ArtistMatch], limit: int = 30
) -> list[dict]:
    """Tracks that fit the matched genres and artists, at most PER_ARTIST per artist."""
    weights = genre_weights(genres, artists)
    if not weights and not artists:
        return []
    params = {
        "genres": list(weights),
        "weights": list(weights.values()),
        "artist_ids": [a.spotify_id for a in artists],
        "bonus": NAMED_ARTIST_BONUS,
        "per_artist": PER_ARTIST,
        "limit": limit,
    }
    return conn.execute(CRITERIA_SQL, params).fetchall()


def search_tracks(conn: Connection, prompt: str, limit: int = 30, embedder: Embedder | None = None) -> list[dict]:
    """Full-text search, or hybrid search when an embedder is given.

    When embedding the prompt fails, full-text search answers alone.
    """
    params = {"tsquery": build_tsquery(prompt), "limit": limit}
    vector = None
    if embedder is not None:
        try:
            vector = embedder.embed_query(prompt)
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning("Embedding the prompt failed, using full-text search only: %s", exc)
    if vector is None:
        return conn.execute(LEXICAL_SQL, params).fetchall()
    params |= {
        "embedding": np.asarray(vector, dtype=np.float32),
        "candidates": CANDIDATES,
        "k": RRF_K,
    }
    return conn.execute(HYBRID_SQL, params).fetchall()


def playlist_tracks(
    conn: Connection,
    prompt: str,
    criteria: PromptCriteria | None,
    limit: int = 30,
    embedder: Embedder | None = None,
) -> list[dict]:
    """The playlist for a prompt: criteria search, topped up or replaced by full-text search.

    `criteria` is the parsed prompt, or None when parsing failed. Full-text search fills
    the playlist when the criteria match nothing in the catalog, or too few tracks.
    """
    rows: list[dict] = []
    if criteria is not None:
        rows = search_by_criteria(
            conn, match_genres(conn, criteria.genres), match_artists(conn, criteria.artists), limit
        )
    if len(rows) < limit:
        seen = {r["spotify_id"] for r in rows}
        extra = [r for r in search_tracks(conn, prompt, limit, embedder) if r["spotify_id"] not in seen]
        rows += extra[: limit - len(rows)]
    return rows
