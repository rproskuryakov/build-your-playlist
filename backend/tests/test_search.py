from app.matching import ArtistMatch
from app.search import (
    ARTIST_GENRE_WEIGHT,
    CRITERIA_SQL,
    PER_ARTIST,
    genre_weights,
    search_by_criteria,
)


class FakeConn:
    def __init__(self, rows=()):
        self.rows, self.calls = list(rows), []

    def execute(self, sql, params):
        self.calls.append((sql, params))
        return self

    def fetchall(self):
        return self.rows


def test_genre_weights_favour_earlier_genres_and_then_artist_genres():
    weights = genre_weights(
        ["french hip hop", "boom bap"],
        [ArtistMatch("a1", "IAM", ["french hip hop", "rap marseille"])],
    )
    assert weights == {"french hip hop": 1.0, "boom bap": 0.8, "rap marseille": ARTIST_GENRE_WEIGHT}


def test_search_by_criteria_passes_weights_and_artist_ids():
    conn = FakeConn([{"spotify_id": "t1"}])
    rows = search_by_criteria(conn, ["boom bap"], [ArtistMatch("a1", "IAM", ["french hip hop"])], limit=5)
    assert rows == [{"spotify_id": "t1"}]
    sql, params = conn.calls[0]
    assert sql == CRITERIA_SQL
    assert params["genres"] == ["boom bap", "french hip hop"]
    assert params["weights"] == [1.0, ARTIST_GENRE_WEIGHT]
    assert params["artist_ids"] == ["a1"]
    assert params["per_artist"] == PER_ARTIST and params["limit"] == 5


def test_search_by_criteria_without_criteria_runs_no_query():
    conn = FakeConn()
    assert search_by_criteria(conn, [], []) == [] and conn.calls == []


def test_criteria_sql_scores_artists_and_samples_their_tracks():
    assert "FROM track_artists a" in CRITERIA_SQL
    assert "CROSS JOIN LATERAL" in CRITERIA_SQL and "LIMIT %(per_artist)s" in CRITERIA_SQL
