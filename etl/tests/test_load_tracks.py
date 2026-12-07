import json

from etl_tracks.load import COLUMNS, UPSERT_SQL, artist_tracks, load, read_rows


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
