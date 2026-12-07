from app.matching import (
    ARTISTS_SQL,
    GENRES_SQL,
    ArtistMatch,
    match_artists,
    match_genres,
)


class FakeConn:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def execute(self, sql, params):
        self.calls.append((sql, params))
        return self

    def fetchall(self):
        return self.rows


def test_match_genres_keeps_order_and_drops_duplicates():
    conn = FakeConn([{"name": "french hip hop"}, {"name": "hip hop"}, {"name": "french hip hop"}])
    assert match_genres(conn, ["french hip hop", "90s hip hop", "French Hip Hop"]) == ["french hip hop", "hip hop"]
    sql, params = conn.calls[0]
    assert sql == GENRES_SQL and params["names"] == ["french hip hop", "90s hip hop", "French Hip Hop"]


def test_match_genres_skips_the_query_for_no_names():
    conn = FakeConn([])
    assert match_genres(conn, []) == [] and conn.calls == []


def test_genres_sql_reads_the_vocabulary_view():
    assert "FROM track_genres" in GENRES_SQL and "similarity(" in GENRES_SQL


def test_match_artists_keeps_the_first_match_per_artist():
    conn = FakeConn([
        {"spotify_id": "a1", "name": "Ásgeir", "genres": ["icelandic folk"]},
        {"spotify_id": "a2", "name": "IAM", "genres": ["french hip hop"]},
        {"spotify_id": "a1", "name": "Ásgeir", "genres": ["icelandic folk"]},
    ])
    assert match_artists(conn, ["asgeir", "IAM", "Ásgeir"]) == [
        ArtistMatch("a1", "Ásgeir", ["icelandic folk"]),
        ArtistMatch("a2", "IAM", ["french hip hop"]),
    ]
    assert conn.calls[0][0] == ARTISTS_SQL


def test_match_artists_skips_the_query_for_no_names():
    conn = FakeConn([])
    assert match_artists(conn, []) == [] and conn.calls == []


def test_artists_sql_compares_normalized_names():
    assert "FROM track_artists" in ARTISTS_SQL and "name_key(q.name)" in ARTISTS_SQL
