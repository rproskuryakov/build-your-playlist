import json
import sqlite3
import zipfile

import h5py
import numpy as np

from etl_msd.load import (
    FEATURE_COLUMNS,
    Matches,
    catalog_keys,
    echonest_links,
    lastfm_rows,
    load,
    read_lastfm,
    read_summary,
    tag_rows,
)

CATALOG = [
    ("sp1", "The Beatles", "Let It Be - Remastered 2009", "A1"),
    ("sp2", "Beatles", "Help!", "A1"),
    ("sp3", "Sigur Rós", "Hoppípolla", "A2"),
    ("sp4", "Nobody", "Not In MSD", "A3"),
    ("sp5", "The Beatles", "Help! - Remastered 2009", "A1"),
]

SONGS = [
    # track id, artist id, artist, title, tempo, year
    ("TR1", "AR1", "The Beatles", "Let It Be", 72.0, 1970),
    ("TR1b", "AR1", "Beatles", "Let it be (live)", 70.0, 0),
    ("TR2", "AR1", "The Beatles", "Help!", 0.0, 1965),
    ("TR3", "AR2", "Sigur Ros", "Hoppipolla", 80.0, 2005),
    ("TR4", "AR9", "Someone Else", "Elsewhere", 120.0, 2001),
]


def write_summary(path):
    analysis = np.array(
        [(t, tempo, 5, 0.6, 1, 0.7, -8.5, 4, 200.0) for t, _, _, _, tempo, _ in SONGS],
        dtype=[("track_id", "S18"), ("tempo", "f8"), ("key", "i4"), ("key_confidence", "f8"), ("mode", "i4"),
               ("mode_confidence", "f8"), ("loudness", "f8"), ("time_signature", "i4"), ("duration", "f8")],
    )
    metadata = np.array(
        [(a.encode(), n.encode(), title.encode()) for _, a, n, title, _, _ in SONGS],
        dtype=[("artist_id", "S18"), ("artist_name", "S100"), ("title", "S100")],
    )
    musicbrainz = np.array([(y,) for *_, y in SONGS], dtype=[("year", "i4")])
    with h5py.File(path, "w") as f:
        f["analysis/songs"] = analysis
        f["metadata/songs"] = metadata
        f["musicbrainz/songs"] = musicbrainz


def matched(tmp_path):
    write_summary(tmp_path / "summary.h5")
    matches = Matches(catalog_keys(CATALOG))
    features = list(matches.features(read_summary(tmp_path / "summary.h5")))
    return matches, features


def test_features_match_by_normalized_artist_and_title(tmp_path):
    matches, features = matched(tmp_path)
    assert [f["spotify_id"] for f in features] == ["sp1", "sp2", "sp5", "sp3"]
    first = features[0]
    assert set(first) == set(FEATURE_COLUMNS)
    assert first["msd_track_id"] == "TR1" and first["tempo"] == 72.0 and first["year"] == 1970
    assert first["artist_spotify_id"] == "A1"
    assert matches.track == {"TR1": ["sp1"], "TR1b": ["sp1"], "TR2": ["sp2", "sp5"], "TR3": ["sp3"]}


def test_features_turn_msd_zeros_into_nulls(tmp_path):
    _, features = matched(tmp_path)
    help_ = next(f for f in features if f["spotify_id"] == "sp2")
    assert help_["tempo"] is None and help_["year"] == 1965


def test_msd_artists_map_to_the_catalog_artist_of_their_tracks(tmp_path):
    matches, _ = matched(tmp_path)
    assert matches.artist("AR1") == "A1"
    assert matches.artist("AR9") is None


def test_tag_rows_lowercase_dedupe_and_drop_weak_tags():
    rows = list(tag_rows("sp1", [["Chill", "100"], ["chill ", "90"], ["rare", "3"], ["x" * 41, "50"]]))
    assert rows == [{"spotify_id": "sp1", "tag": "chill", "weight": 100}]


def test_lastfm_rows_keep_matched_tracks_and_link_their_artists(tmp_path):
    matches, _ = matched(tmp_path)
    docs = [
        {"track_id": "TR1", "tags": [["classic rock", "100"]], "similars": [["TR3", 0.5], ["TR2", 1.0]]},
        {"track_id": "TR1b", "tags": [["classic rock", "80"], ["mellow", "40"]], "similars": [["TR3", 0.25]]},
        {"track_id": "TR2", "tags": [["beatles", "100"]], "similars": []},
        {"track_id": "TR4", "tags": [["ignored", "100"]], "similars": []},
    ]
    archive = tmp_path / "lastfm.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for doc in docs:
            z.writestr(f"lastfm/{doc['track_id']}.json", json.dumps(doc))
    tags, links = lastfm_rows(read_lastfm([archive]), matches)
    assert {(t["spotify_id"], t["tag"], t["weight"]) for t in tags} == {
        ("sp1", "classic rock", 100), ("sp1", "mellow", 40), ("sp2", "beatles", 100), ("sp5", "beatles", 100),
    }
    # Same-artist similars (TR2) are not links; the two TR3 scores add up.
    assert links == [{"spotify_id": "A1", "similar_spotify_id": "A2", "source": "lastfm", "weight": 0.75}]


def test_echonest_links_need_both_artists_in_the_catalog(tmp_path):
    matches, _ = matched(tmp_path)
    db = tmp_path / "similarity.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE similarity (target text, similar text)")
        conn.executemany("INSERT INTO similarity VALUES (?, ?)", [("AR1", "AR2"), ("AR1", "AR9"), ("AR1", "AR1")])
    assert echonest_links(db, matches) == [
        {"spotify_id": "A1", "similar_spotify_id": "A2", "source": "echonest", "weight": 1.0}
    ]


class FakeCopy:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def write_row(self, row):
        self.rows.append(row)


class FakeConn:
    def __init__(self):
        self.executed, self.copied, self.committed = [], {}, False

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, *args):
        self.executed.append(sql)

    def copy(self, sql):
        table = sql.split()[1]
        return FakeCopy(self.copied.setdefault(table, []))

    def commit(self):
        self.committed = True


def test_load_replaces_the_tables_and_refreshes_the_views():
    conn = FakeConn()
    load(conn, [], [{"spotify_id": "sp1", "tag": "chill", "weight": 100}], [])
    assert conn.executed[0] == "TRUNCATE track_features, track_tags, artist_links"
    assert conn.copied["track_tags"] == [["sp1", "chill", 100]]
    assert conn.executed[-2:] == ["REFRESH MATERIALIZED VIEW artist_tags", "REFRESH MATERIALIZED VIEW tag_names"]
    assert conn.committed


class FakeR2:
    def __init__(self, keys=()):
        self.keys, self.uploaded, self.downloaded = set(keys), [], []

    def head_object(self, Bucket, Key):
        from botocore.exceptions import ClientError

        if Key not in self.keys:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")

    def download_file(self, bucket, key, dest):
        self.downloaded.append(key)
        open(dest, "w").close()

    def upload_file(self, src, bucket, key):
        self.uploaded.append(key)
        self.keys.add(key)


def test_fetch_prefers_r2_then_the_msd_site_and_keeps_what_it_downloads(tmp_path, monkeypatch):
    from etl_msd import load as module

    monkeypatch.setenv("R2_BUCKET_NAME", "bucket")
    monkeypatch.setattr(module.urllib.request, "urlretrieve", lambda url, dest: open(dest, "w").close())
    (tmp_path / "lastfm_test.zip").touch()
    client = FakeR2({"msd/msd_summary_file.h5"})
    module.fetch(tmp_path, ["msd_summary_file.h5", "lastfm_train.zip", "lastfm_test.zip", "artist_similarity.db"], client)
    assert client.downloaded == ["msd/msd_summary_file.h5"]
    assert client.uploaded == ["msd/lastfm_train.zip"]
    assert (tmp_path / "lastfm_train.zip").exists() and not (tmp_path / "artist_similarity.db").exists()
    assert not list(tmp_path.glob("*.part"))
