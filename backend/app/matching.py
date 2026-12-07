"""Match the names in parsed prompt criteria to the names used in the catalog."""

from dataclasses import dataclass

from psycopg import Connection

# Below this trigram similarity a near-miss is more often a different genre
# ("french rap" -> "french rock" scores 0.53) than a spelling of the same one
# ("90s hip hop" -> "hip hop" scores 0.64).
GENRE_MIN_SIMILARITY = 0.6

# Artist names rarely differ by more than accents and case, which name_key() removes, so
# fuzzy matching is only a fallback for small spelling differences.
ARTIST_MIN_SIMILARITY = 0.7

GENRES_SQL = """
SELECT m.name
FROM unnest(%(names)s::text[]) WITH ORDINALITY AS q(name, ord)
CROSS JOIN LATERAL (
    SELECT g.name, similarity(g.name, q.name) AS sim
    FROM track_genres g
    ORDER BY g.name <-> q.name, g.track_count DESC
    LIMIT 1
) m
WHERE m.sim >= %(min_similarity)s
ORDER BY q.ord
"""


def match_genres(conn: Connection, names: list[str]) -> list[str]:
    """The catalog genre closest to each name, in the given order, without duplicates.

    A name with no close enough catalog genre is dropped.
    """
    if not names:
        return []
    rows = conn.execute(GENRES_SQL, {"names": names, "min_similarity": GENRE_MIN_SIMILARITY}).fetchall()
    return list(dict.fromkeys(_first(row) for row in rows))


ARTISTS_SQL = """
SELECT m.spotify_id, m.name, m.genres
FROM unnest(%(names)s::text[]) WITH ORDINALITY AS q(name, ord)
CROSS JOIN LATERAL (
    SELECT a.spotify_id, a.name, a.genres, similarity(a.key, name_key(q.name)) AS sim
    FROM track_artists a
    ORDER BY a.key = name_key(q.name) DESC, a.key <-> name_key(q.name), a.track_count DESC
    LIMIT 1
) m
WHERE m.sim >= %(min_similarity)s
ORDER BY q.ord
"""


@dataclass(frozen=True)
class ArtistMatch:
    spotify_id: str
    name: str
    genres: list[str]


def match_artists(conn: Connection, names: list[str]) -> list[ArtistMatch]:
    """The catalog artist for each name, in the given order, without duplicates.

    Names compare without case or accents; a name with no close enough artist is dropped.
    """
    if not names:
        return []
    rows = conn.execute(ARTISTS_SQL, {"names": names, "min_similarity": ARTIST_MIN_SIMILARITY}).fetchall()
    matches: dict[str, ArtistMatch] = {}
    for row in rows:
        match = ArtistMatch(*_values(row, "spotify_id", "name", "genres"))
        matches.setdefault(match.spotify_id, match)
    return list(matches.values())


def _first(row) -> str:
    return _values(row, "name")[0]


def _values(row, *keys: str) -> tuple:
    """Columns of a row from a dict_row or a tuple cursor."""
    return tuple(row[k] for k in keys) if isinstance(row, dict) else tuple(row[: len(keys)])
