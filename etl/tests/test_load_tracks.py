import json

from etl_tracks.load import (
    ARTIST_UPSERT_SQL,
    COLUMNS,
    UPSERT_SQL,
    artist_row,
    artist_tracks,
    load,
    read_rows,
)


def track(tid, title):
    return {"spotify_id": tid, "title": title, "preview_url": None}


def profile(aid, name, releases, genres=("pop",)):
    return {"spotify_id": aid, "name": name, "genres": list(genres), "releases": releases}


def test_artist_tracks_keeps_each_song_once_from_its_earliest_release():
    p = profile("A", "Artist", [
        {"type": "album", "release_date": "2020-05-01", "tracks": [track("t2", "Song"), track("t3", "Other")]},
        {"type": "single", "release_date": "2020-01-01", "tracks": [track("t1", "song ")]},
    ])
    rows = list(artist_tracks(p))
    assert [r["spotify_id"] for r in rows] == ["t1", "t3"]
    assert rows[0] == {
        "spotify_id": "t1", "title": "song ", "artist": "Artist", "artist_spotify_id": "A",
        "genres": ["pop"], "preview_url": None,
    }


def test_artist_tracks_skips_appears_on_and_untitled_tracks():
    p = profile("A", "Artist", [
        {"type": "appears_on", "release_date": "2020", "tracks": [track("t1", "Feature")]},
        {"type": "album", "release_date": "2021", "tracks": [track("t2", None), track("t3", "Own")]},
    ])
    assert [r["spotify_id"] for r in artist_tracks(p)] == ["t3"]


def test_read_rows_keeps_the_first_artist_for_a_shared_track_id():
    lines = [
        json.dumps(profile("A", "First", [{"type": "album", "release_date": "2020", "tracks": [track("t1", "Duet")]}])),
        json.dumps(profile("B", "Second", [{"type": "album", "release_date": "2020", "tracks": [track("t1", "Duet")]}])),
        json.dumps({"spotify_id": "C", "name": None, "releases": []}),
    ]
    assert [r["artist"] for r in read_rows(lines)] == ["First"]


def test_upsert_sql_clears_stale_embeddings():
    assert "ON CONFLICT (spotify_id)" in UPSERT_SQL
    assert all(c in UPSERT_SQL for c in COLUMNS)
    assert "THEN NULL ELSE tracks.embedding" in UPSERT_SQL


def test_load_refreshes_the_genre_and_artist_views():
    executed = []

    class Copy:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def write_row(self, row):
            pass

    class Cursor(Copy):
        def execute(self, sql):
            executed.append(sql)

        def copy(self, sql):
            return Copy()

    class Conn:
        def cursor(self):
            return Cursor()

        def commit(self):
            pass

    assert load(Conn(), [{c: None for c in COLUMNS}]) == 1
    assert executed[-2:] == [
        "REFRESH MATERIALIZED VIEW track_genres",
        "REFRESH MATERIALIZED VIEW track_artists",
    ]


def test_artist_row_keeps_the_facts_that_ground_a_description():
    p = profile("A", "Artist", [
        {"type": "album", "title": "Later", "release_date": "2019-03-01", "tracks": []},
        {"type": "appears_on", "title": "Guest", "release_date": "1990", "tracks": []},
        {"type": "single", "title": "First", "release_date": "2004", "tracks": []},
    ]) | {"followers": 12, "fans_also_like": [{"name": "B"}, {"name": None}, {"name": "C"}]}
    assert artist_row(p) == {
        "spotify_id": "A", "name": "Artist", "followers": 12, "genres": ["pop"],
        "first_year": 2004, "last_year": 2019, "releases": ["First", "Later"], "similar_artists": ["B", "C"],
    }


def test_read_rows_collects_only_artists_with_tracks():
    artists = []
    lines = [
        json.dumps(profile("A", "With", [{"type": "album", "release_date": "2020", "tracks": [track("t1", "S")]}])),
        json.dumps(profile("B", "Guest only", [{"type": "appears_on", "release_date": "2020",
                                                "tracks": [track("t2", "S")]}])),
    ]
    list(read_rows(lines, artists))
    assert [a["spotify_id"] for a in artists] == ["A"]


def test_artist_upsert_clears_the_description_when_facts_change_but_not_followers():
    assert "ON CONFLICT (spotify_id)" in ARTIST_UPSERT_SQL
    assert "description = CASE WHEN" in ARTIST_UPSERT_SQL and "embedding = CASE WHEN" in ARTIST_UPSERT_SQL
    facts = ARTIST_UPSERT_SQL.split("CASE WHEN")[1].split("THEN")[0]
    assert "EXCLUDED.genres" in facts and "followers" not in facts
