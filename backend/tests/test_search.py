from app.matching import ArtistMatch
from app.prompt_parser import PromptCriteria
from app.search import (
    ARTIST_GENRE_WEIGHT,
    CRITERIA_SQL,
    PER_ARTIST,
    genre_weights,
    playlist_tracks,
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


def track(tid):
    return {"spotify_id": tid}


def patch_search(monkeypatch, criteria_rows, text_rows):
    from app import search

    calls = {}
    monkeypatch.setattr(search, "match_genres", lambda conn, names: names)
    monkeypatch.setattr(search, "match_artists", lambda conn, names: [])

    def by_criteria(conn, genres, artists, limit):
        calls["criteria"] = genres
        return [track(t) for t in criteria_rows]

    def by_text(conn, prompt, limit, embedder=None):
        calls["text"] = prompt
        return [track(t) for t in text_rows]

    monkeypatch.setattr(search, "search_by_criteria", by_criteria)
    monkeypatch.setattr(search, "search_tracks", by_text)
    return calls


def test_playlist_uses_criteria_alone_when_they_fill_it(monkeypatch):
    calls = patch_search(monkeypatch, ["a", "b"], ["x"])
    rows = playlist_tracks(None, "prompt", PromptCriteria(genres=["boom bap"]), limit=2)
    assert [r["spotify_id"] for r in rows] == ["a", "b"]
    assert calls == {"criteria": ["boom bap"]}


def test_playlist_tops_up_with_full_text_results_it_does_not_have(monkeypatch):
    patch_search(monkeypatch, ["a"], ["a", "x", "y"])
    rows = playlist_tracks(None, "prompt", PromptCriteria(genres=["boom bap"]), limit=2)
    assert [r["spotify_id"] for r in rows] == ["a", "x"]


def test_playlist_falls_back_to_full_text_without_criteria(monkeypatch):
    calls = patch_search(monkeypatch, ["a"], ["x"])
    assert [r["spotify_id"] for r in playlist_tracks(None, "prompt", None, limit=2)] == ["x"]
    assert "criteria" not in calls


def test_full_text_answers_alone_when_embedding_the_prompt_fails():
    import httpx

    from app.search import LEXICAL_SQL, search_tracks

    class Failing:
        def embed_query(self, text):
            raise httpx.ConnectError("down")

    conn = FakeConn([{"spotify_id": "t1"}])
    assert search_tracks(conn, "boom bap", 5, Failing()) == [{"spotify_id": "t1"}]
    assert conn.calls[0][0] == LEXICAL_SQL
