"""Track search.

- `search_by_artists`: tracks by the best-fitting artists, at most PER_ARTIST each. Artists
  are ranked by the genres a parsed prompt resolved to, the artists it named and those
  Last.fm listeners link to them (artist_links, MSD), and how
  often their tracks fall in the prompt's tempo range (track_features, MSD) and, with
  semantic search on, also by how close their description's embedding is to the
  prompt's (app/index_artists.py); the two rankings are fused (RRF). With a TTMR++ query
  (app/track_rerank.py), the best artists' tracks are then reordered by how close their
  preview's audio embedding is to the prompt, fused with their artist's rank.
- `search_tracks`: Postgres full-text search on the raw prompt. It fills the playlist when
  the prompt cannot be parsed, or the artists above give too few tracks.
"""

import logging
import re

import httpx
import numpy as np
from psycopg import Connection

from .embeddings import Embedder
from .matching import ArtistMatch, match_artists, match_genres
from .prompt_parser import PromptCriteria
from .track_rerank import TextEncoder, rerank_query

PER_ARTIST = 2  # most tracks one artist contributes to a playlist
NAMED_ARTIST_BONUS = 2.0  # on top of genre fit, for tracks by an artist the prompt named
ARTIST_GENRE_WEIGHT = 0.5  # a genre known only from a named artist counts this much
# Tempo is known only for the ~11% of tracks matched to the Million Song Dataset, so it
# nudges the ranking rather than filters: an artist gains up to TEMPO_WEIGHT when all its
# known tempos fall in the prompt's range and loses as much when none do; an artist with
# fewer than TEMPO_MIN_TRACKS known tempos is left alone.
TEMPO_WEIGHT = 0.5
TEMPO_MIN_TRACKS = 3
# Artists Last.fm links to a named artist (its tracks' similar tracks) join the candidates:
# each named artist's SIMILAR_LIMIT strongest links, with a bonus up to SIMILAR_BONUS by
# link strength relative to that artist's strongest link.
SIMILAR_BONUS = 1.0
SIMILAR_LIMIT = 20

# Every track of an artist carries the artist's genres, so score the few thousand artists
# rather than the million tracks, then sample tracks of the best ones.
WANTED_SQL = """
wanted(genre, weight) AS (
    SELECT * FROM unnest(%(genres)s::text[], %(weights)s::float8[])
),
-- Share of each artist's tracks with a known tempo that fall in the prompt's range.
-- track_features carries the artist (migration 0010), so this never touches tracks.
tempo_fit AS (
    SELECT f.artist_spotify_id AS spotify_id,
           avg((f.tempo BETWEEN %(tempo_min)s::float8 AND %(tempo_max)s::float8)::int) AS fit
    FROM track_features f
    WHERE %(tempo_min)s::float8 IS NOT NULL AND f.tempo IS NOT NULL AND f.artist_spotify_id IS NOT NULL
    GROUP BY f.artist_spotify_id
    HAVING count(*) >= %(tempo_min_tracks)s
),
linked_artists AS (
    SELECT similar_spotify_id AS spotify_id, max(strength) AS strength
    FROM (
        SELECT l.similar_spotify_id,
               l.weight / max(l.weight) OVER (PARTITION BY l.spotify_id) AS strength,
               row_number() OVER (PARTITION BY l.spotify_id ORDER BY l.weight DESC) AS link_rank
        FROM artist_links l
        WHERE l.spotify_id = ANY(%(artist_ids)s::text[])
    ) links
    WHERE link_rank <= %(similar_limit)s
    GROUP BY similar_spotify_id
)"""

CRITERIA_SCORE_SQL = """
(SELECT coalesce(sum(w.weight), 0) FROM wanted w WHERE w.genre = ANY(a.genres))
+ CASE WHEN a.spotify_id = ANY(%(artist_ids)s::text[]) THEN %(bonus)s ELSE 0 END
+ %(tempo_weight)s * coalesce((SELECT 2 * tf.fit - 1 FROM tempo_fit tf WHERE tf.spotify_id = a.spotify_id), 0)
+ %(similar_bonus)s * coalesce((SELECT s.strength FROM linked_artists s WHERE s.spotify_id = a.spotify_id), 0)"""

CRITERIA_FILTER_SQL = """(a.genres && %(genres)s::text[] OR a.spotify_id = ANY(%(artist_ids)s::text[])
     OR a.spotify_id IN (SELECT s.spotify_id FROM linked_artists s))"""

SAMPLE_TRACKS_SQL = """
SELECT t.spotify_id, t.title, t.artist, t.genres, t.preview_url, r.score
FROM ranked r
CROSS JOIN LATERAL (
    -- Tracks in the prompt's tempo range first, when it has one and their tempo is known.
    SELECT t.* FROM tracks t
    LEFT JOIN track_features f USING (spotify_id)
    WHERE t.artist_spotify_id = r.spotify_id
    ORDER BY coalesce(f.tempo BETWEEN %(tempo_min)s::float8 AND %(tempo_max)s::float8, false) DESC,
             t.preview_url IS NULL, random()
    LIMIT %(per_artist)s
) t
ORDER BY r.score DESC, random()
LIMIT %(limit)s
"""

# Second stage, when the prompt has a TTMR++ embedding: up to RERANK_PER_ARTIST tracks of
# each ranked artist, those with a track_ttmr vector first, scored by reciprocal rank
# fusion of the artist's rank and the track's closeness to the prompt among all of them,
# then the best PER_ARTIST of each artist. Tracks without a vector rank by artist alone.
RERANK_TRACKS_SQL = """,
artist_rank AS (
    SELECT spotify_id, row_number() OVER (ORDER BY score DESC) AS rank FROM ranked
),
candidates AS (
    SELECT t.spotify_id, t.title, t.artist, t.genres, t.preview_url, t.artist_spotify_id,
           ar.rank AS artist_rank, t.distance
    FROM artist_rank ar
    CROSS JOIN LATERAL (
        SELECT t.*, e.embedding <=> %(audio_query)s AS distance
        FROM tracks t
        LEFT JOIN track_ttmr e USING (spotify_id)
        LEFT JOIN track_features f USING (spotify_id)
        WHERE t.artist_spotify_id = ar.spotify_id
        ORDER BY e.embedding IS NULL,
                 coalesce(f.tempo BETWEEN %(tempo_min)s::float8 AND %(tempo_max)s::float8, false) DESC,
                 t.preview_url IS NULL, random()
        LIMIT %(rerank_per_artist)s
    ) t
),
scored AS (
    SELECT c.*,
           1.0 / (%(k)s + c.artist_rank)
           + CASE WHEN c.distance IS NULL THEN 0
                  ELSE 1.0 / (%(k)s + row_number() OVER (ORDER BY c.distance)) END AS score
    FROM candidates c
)
SELECT spotify_id, title, artist, genres, preview_url, score
FROM (
    SELECT s.*, row_number() OVER (PARTITION BY s.artist_spotify_id ORDER BY s.score DESC) AS n
    FROM scored s
) s
WHERE n <= %(per_artist)s
ORDER BY score DESC
LIMIT %(limit)s
"""

CRITERIA_RANKED_SQL = f"""
WITH {WANTED_SQL},
ranked AS (
    SELECT a.spotify_id, {CRITERIA_SCORE_SQL} AS score
    FROM track_artists a
    WHERE {CRITERIA_FILTER_SQL}
    ORDER BY score DESC, random()
    LIMIT %(limit)s
)"""
CRITERIA_SQL = CRITERIA_RANKED_SQL + SAMPLE_TRACKS_SQL
CRITERIA_RERANK_SQL = CRITERIA_RANKED_SQL + RERANK_TRACKS_SQL

# Many artists share a genre score, so closeness to the prompt breaks those ties, and the
# artists closest to the prompt join through the fusion even when no genre matched.
SEMANTIC_RANKED_SQL = f"""
WITH {WANTED_SQL},
criteria AS (
    SELECT a.spotify_id,
           row_number() OVER (ORDER BY {CRITERIA_SCORE_SQL} DESC, v.embedding <=> %(embedding)s NULLS LAST)
           AS rank
    FROM track_artists a
    LEFT JOIN artists v ON v.spotify_id = a.spotify_id
    WHERE {CRITERIA_FILTER_SQL}
    ORDER BY rank
    LIMIT %(candidates)s
),
semantic AS (
    SELECT v.spotify_id, row_number() OVER (ORDER BY v.embedding <=> %(embedding)s) AS rank
    FROM artists v
    WHERE v.embedding IS NOT NULL
    ORDER BY v.embedding <=> %(embedding)s
    LIMIT %(candidates)s
),
ranked AS (
    SELECT spotify_id,
           coalesce(1.0 / (%(k)s + criteria.rank), 0) + coalesce(1.0 / (%(k)s + semantic.rank), 0) AS score
    FROM criteria
    FULL OUTER JOIN semantic USING (spotify_id)
    ORDER BY score DESC
    LIMIT %(limit)s
)"""
SEMANTIC_SQL = SEMANTIC_RANKED_SQL + SAMPLE_TRACKS_SQL
SEMANTIC_RERANK_SQL = SEMANTIC_RANKED_SQL + RERANK_TRACKS_SQL

log = logging.getLogger(__name__)

RRF_K = 60  # reciprocal-rank-fusion constant; 60 is the usual default
CANDIDATES = 50  # how many artists each of the two rankings contributes
RERANK_PER_ARTIST = 8  # tracks of each ranked artist the second stage chooses among

LEXICAL_SQL = """
SELECT t.spotify_id, t.title, t.artist, t.genres, t.preview_url, ts_rank_cd(t.search_tsv, q.query) AS score
FROM tracks t, to_tsquery('english', %(tsquery)s) AS q(query)
WHERE %(tsquery)s <> '' AND t.search_tsv @@ q.query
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


def search_by_artists(
    conn: Connection,
    genres: list[str],
    artists: list[ArtistMatch],
    limit: int = 30,
    embedding: list[float] | None = None,
    tempo: tuple[float, float] | None = None,
    audio_query: list[float] | None = None,
) -> list[dict]:
    """Tracks by the artists that best fit the matched genres and artists, the tempo range
    (low, high BPM) when given, and, when a prompt embedding is given, the prompt's sound;
    at most PER_ARTIST tracks per artist. With `audio_query`, the prompt's TTMR++
    embedding, the tracks are chosen and ordered by how close their audio is to it."""
    weights = genre_weights(genres, artists)
    if not weights and not artists and embedding is None:
        return []
    params = {
        "genres": list(weights),
        "weights": list(weights.values()),
        "artist_ids": [a.spotify_id for a in artists],
        "bonus": NAMED_ARTIST_BONUS,
        "tempo_min": tempo[0] if tempo else None,
        "tempo_max": tempo[1] if tempo else None,
        "tempo_weight": TEMPO_WEIGHT,
        "tempo_min_tracks": TEMPO_MIN_TRACKS,
        "similar_bonus": SIMILAR_BONUS,
        "similar_limit": SIMILAR_LIMIT,
        "per_artist": PER_ARTIST,
        "limit": limit,
        "k": RRF_K,
    }
    rerank = audio_query is not None
    if rerank:
        params |= {"audio_query": np.asarray(audio_query, dtype=np.float32), "rerank_per_artist": RERANK_PER_ARTIST}
    if embedding is None:
        return conn.execute(CRITERIA_RERANK_SQL if rerank else CRITERIA_SQL, params).fetchall()
    params |= {"embedding": np.asarray(embedding, dtype=np.float32), "candidates": CANDIDATES}
    return conn.execute(SEMANTIC_RERANK_SQL if rerank else SEMANTIC_SQL, params).fetchall()


def prompt_embedding(embedder: Embedder, prompt: str, criteria: PromptCriteria | None) -> list[float] | None:
    """The prompt's embedding, with the moods Gemini read into it; None when embedding fails."""
    text = prompt
    if criteria is not None and criteria.moods:
        text += f" (mood: {', '.join(criteria.moods)})"
    try:
        return embedder.embed_query(text)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("Embedding the prompt failed, searching without it: %s", exc)
        return None


def search_tracks(conn: Connection, prompt: str, limit: int = 30) -> list[dict]:
    """Full-text search on the raw prompt."""
    return conn.execute(LEXICAL_SQL, {"tsquery": build_tsquery(prompt), "limit": limit}).fetchall()


def playlist_tracks(
    conn: Connection,
    prompt: str,
    criteria: PromptCriteria | None,
    limit: int = 30,
    embedder: Embedder | None = None,
    text_encoder: TextEncoder | None = None,
) -> list[dict]:
    """The playlist for a prompt: tracks of the best-fitting artists, topped up by full-text search.

    `criteria` is the parsed prompt, or None when parsing failed. `embedder` turns on
    semantic search, and `text_encoder` (TTMR++) the reranking of the artists' tracks.
    Full-text search fills the playlist when neither finds enough tracks.
    """
    genres: list[str] = []
    artists: list[ArtistMatch] = []
    if criteria is not None:
        genres, artists = match_genres(conn, criteria.genres), match_artists(conn, criteria.artists)
    embedding = prompt_embedding(embedder, prompt, criteria) if embedder is not None else None
    tempo = criteria.tempo if criteria is not None else None
    audio_query = rerank_query(text_encoder, prompt, criteria) if text_encoder is not None else None
    rows = search_by_artists(conn, genres, artists, limit, embedding, tempo=tempo, audio_query=audio_query)
    if len(rows) < limit:
        seen = {r["spotify_id"] for r in rows}
        extra = [r for r in search_tracks(conn, prompt, limit) if r["spotify_id"] not in seen]
        rows += extra[: limit - len(rows)]
    return rows
