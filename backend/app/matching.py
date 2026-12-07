"""Match the names in parsed prompt criteria to the names used in the catalog."""

from psycopg import Connection

# Below this trigram similarity a near-miss is more often a different genre
# ("french rap" -> "french rock" scores 0.53) than a spelling of the same one
# ("90s hip hop" -> "hip hop" scores 0.64).
GENRE_MIN_SIMILARITY = 0.6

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


def _first(row) -> str:
    return row["name"] if isinstance(row, dict) else row[0]
