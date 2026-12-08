import pytest

from app.matching import ArtistMatch
from app.prompt_parser import PromptCriteria
from app.search import (
    ARTIST_GENRE_WEIGHT,
    CRITERIA_RERANK_SQL,
    CRITERIA_SQL,
    PER_ARTIST,
    RERANK_PER_ARTIST,
    SEMANTIC_RERANK_SQL,
    SEMANTIC_SQL,
    TEMPO_WEIGHT,
    genre_weights,
    playlist_tracks,
    prompt_embedding,
    search_by_artists,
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


def test_search_by_artists_passes_weights_and_artist_ids():
    conn = FakeConn([{"spotify_id": "t1"}])
    rows = search_by_artists(conn, ["boom bap"], [ArtistMatch("a1", "IAM", ["french hip hop"])], limit=5)
    assert rows == [{"spotify_id": "t1"}]
    sql, params = conn.calls[0]
    assert sql == CRITERIA_SQL
    assert params["genres"] == ["boom bap", "french hip hop"]
    assert params["weights"] == [1.0, ARTIST_GENRE_WEIGHT]
    assert params["artist_ids"] == ["a1"]
    assert params["per_artist"] == PER_ARTIST and params["limit"] == 5
    assert params["tempo_min"] is None and params["tempo_max"] is None


def test_search_by_artists_passes_the_tempo_range():
    conn = FakeConn([])
    search_by_artists(conn, ["drum and bass"], [], tempo=(160, 180))
    params = conn.calls[0][1]
    assert (params["tempo_min"], params["tempo_max"]) == (160, 180) and params["tempo_weight"] == TEMPO_WEIGHT


def test_criteria_sql_admits_and_scores_artists_linked_to_named_artists():
    for sql in (CRITERIA_SQL, SEMANTIC_SQL):
        assert "FROM artist_links l" in sql and "l.spotify_id = ANY(%(artist_ids)s::text[])" in sql
        assert "link_rank <= %(similar_limit)s" in sql
        assert "%(similar_bonus)s * coalesce((SELECT s.strength FROM linked_artists s" in sql
        assert "a.spotify_id IN (SELECT s.spotify_id FROM linked_artists s)" in sql


def test_criteria_sql_scores_artists_by_tempo_fit_and_samples_tracks_in_range_first():
    for sql in (CRITERIA_SQL, SEMANTIC_SQL):
        assert "FROM track_features f" in sql and "HAVING count(*) >= %(tempo_min_tracks)s" in sql
        assert "%(tempo_weight)s * coalesce((SELECT 2 * tf.fit - 1" in sql
        assert "ORDER BY coalesce(f.tempo BETWEEN" in sql


def test_search_by_artists_without_criteria_or_embedding_runs_no_query():
    conn = FakeConn()
    assert search_by_artists(conn, [], []) == [] and conn.calls == []


def test_search_by_artists_with_an_embedding_fuses_the_rankings():
    conn = FakeConn([{"spotify_id": "t1"}])
    assert search_by_artists(conn, [], [], limit=5, embedding=[0.1, 0.2]) == [{"spotify_id": "t1"}]
    sql, params = conn.calls[0]
    assert sql == SEMANTIC_SQL and params["embedding"].tolist() == pytest.approx([0.1, 0.2])
    assert params["genres"] == [] and params["k"] == 60


def test_criteria_sql_scores_artists_and_samples_their_tracks():
    assert "FROM track_artists a" in CRITERIA_SQL
    assert "CROSS JOIN LATERAL" in CRITERIA_SQL and "LIMIT %(per_artist)s" in CRITERIA_SQL


def test_semantic_sql_breaks_genre_ties_by_closeness_and_fuses_with_the_closest_artists():
    assert "v.embedding <=> %(embedding)s NULLS LAST" in SEMANTIC_SQL
    assert "FULL OUTER JOIN semantic USING (spotify_id)" in SEMANTIC_SQL


class Embedder:
    def __init__(self, fail=False):
        self.texts, self.fail = [], fail

    def embed_query(self, text):
        import httpx

        if self.fail:
            raise httpx.ConnectError("down")
        self.texts.append(text)
        return [1.0]


def test_prompt_embedding_adds_the_parsed_moods():
    embedder = Embedder()
    assert prompt_embedding(embedder, "rainy day", PromptCriteria(moods=["melancholic", "calm"])) == [1.0]
    assert embedder.texts == ["rainy day (mood: melancholic, calm)"]


def test_prompt_embedding_is_none_when_embedding_fails():
    assert prompt_embedding(Embedder(fail=True), "rainy day", None) is None


def track(tid):
    return {"spotify_id": tid}


def patch_search(monkeypatch, criteria_rows, text_rows):
    from app import search

    calls = {}
    monkeypatch.setattr(search, "match_genres", lambda conn, names: names)
    monkeypatch.setattr(search, "match_artists", lambda conn, names: [])

    def by_artists(conn, genres, artists, limit, embedding=None, tempo=None, audio_query=None):
        calls["criteria"] = genres
        calls["embedding"] = embedding
        if tempo:
            calls["tempo"] = tempo
        if audio_query is not None:
            calls["audio_query"] = audio_query
        return [track(t) for t in criteria_rows] if genres or embedding else []

    def by_text(conn, prompt, limit):
        calls["text"] = prompt
        return [track(t) for t in text_rows]

    monkeypatch.setattr(search, "search_by_artists", by_artists)
    monkeypatch.setattr(search, "search_tracks", by_text)
    return calls


def test_playlist_uses_criteria_alone_when_they_fill_it(monkeypatch):
    calls = patch_search(monkeypatch, ["a", "b"], ["x"])
    rows = playlist_tracks(None, "prompt", PromptCriteria(genres=["boom bap"]), limit=2)
    assert [r["spotify_id"] for r in rows] == ["a", "b"]
    assert calls == {"criteria": ["boom bap"], "embedding": None}


def test_playlist_tops_up_with_full_text_results_it_does_not_have(monkeypatch):
    patch_search(monkeypatch, ["a"], ["a", "x", "y"])
    rows = playlist_tracks(None, "prompt", PromptCriteria(genres=["boom bap"]), limit=2)
    assert [r["spotify_id"] for r in rows] == ["a", "x"]


def test_playlist_falls_back_to_full_text_without_criteria(monkeypatch):
    patch_search(monkeypatch, ["a"], ["x"])
    assert [r["spotify_id"] for r in playlist_tracks(None, "prompt", None, limit=2)] == ["x"]


def test_playlist_searches_by_the_prompt_embedding_without_criteria(monkeypatch):
    calls = patch_search(monkeypatch, ["a", "b"], ["x"])
    rows = playlist_tracks(None, "prompt", None, limit=2, embedder=Embedder())
    assert [r["spotify_id"] for r in rows] == ["a", "b"] and calls["embedding"] == [1.0]


def test_playlist_passes_the_parsed_tempo_range(monkeypatch):
    calls = patch_search(monkeypatch, ["a"], [])
    playlist_tracks(None, "prompt", PromptCriteria(genres=["techno"], tempo_min=125, tempo_max=135), limit=1)
    assert calls["tempo"] == (125, 135)


def test_search_by_artists_with_an_audio_query_reranks_the_tracks():
    for embedding, expected in ((None, CRITERIA_RERANK_SQL), ([0.1], SEMANTIC_RERANK_SQL)):
        conn = FakeConn([])
        search_by_artists(conn, ["techno"], [], limit=5, embedding=embedding, audio_query=[0.5, 0.5])
        sql, params = conn.calls[0]
        assert sql == expected and params["audio_query"].tolist() == pytest.approx([0.5, 0.5])
        assert params["rerank_per_artist"] == RERANK_PER_ARTIST and params["k"] == 60


def test_rerank_sql_fuses_artist_rank_with_audio_closeness_and_caps_tracks_per_artist():
    for sql in (CRITERIA_RERANK_SQL, SEMANTIC_RERANK_SQL):
        assert "LEFT JOIN track_ttmr e USING (spotify_id)" in sql
        assert "ORDER BY e.embedding IS NULL" in sql and "LIMIT %(rerank_per_artist)s" in sql
        assert "1.0 / (%(k)s + c.artist_rank)" in sql
        assert "CASE WHEN c.distance IS NULL THEN 0" in sql
        assert "PARTITION BY s.artist_spotify_id" in sql and "WHERE n <= %(per_artist)s" in sql
    assert CRITERIA_RERANK_SQL.startswith(CRITERIA_SQL.split("SELECT t.spotify_id")[0].rstrip())


class Encoder:
    def __init__(self, fail=False):
        self.fail, self.texts = fail, []

    def embed(self, text):
        if self.fail:
            raise RuntimeError("no model")
        self.texts.append(text)
        return [0.5]


def test_playlist_reranks_by_the_parsed_sound_caption(monkeypatch):
    calls = patch_search(monkeypatch, ["a"], [])
    encoder = Encoder()
    playlist_tracks(None, "rainy day", PromptCriteria(genres=["ambient"], sound="soft piano"), 1, text_encoder=encoder)
    assert calls["audio_query"] == [0.5] and encoder.texts == ["soft piano"]


def test_playlist_reranks_by_the_prompt_and_moods_without_a_caption(monkeypatch):
    patch_search(monkeypatch, ["a"], [])
    encoder = Encoder()
    playlist_tracks(None, "rainy day", PromptCriteria(genres=["ambient"], moods=["calm"]), 1, text_encoder=encoder)
    playlist_tracks(None, "rainy day", None, 1, text_encoder=encoder)
    assert encoder.texts == ["rainy day (mood: calm)", "rainy day"]


def test_playlist_skips_reranking_when_the_encoder_fails(monkeypatch):
    calls = patch_search(monkeypatch, ["a"], [])
    rows = playlist_tracks(None, "rainy day", PromptCriteria(genres=["ambient"]), 1, text_encoder=Encoder(fail=True))
    assert [r["spotify_id"] for r in rows] == ["a"] and "audio_query" not in calls
