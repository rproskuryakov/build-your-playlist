import json
import time

import numpy as np

from etl_essentia import deezer as dz
from etl_essentia.load import (
    CANDIDATES_SQL,
    INSERT_SQL,
    ROW_COLUMNS,
    VARIANT_PATTERN,
    Fetched,
    Track,
    artist_jobs,
    fetch_artist,
    fetch_track,
    row,
)
from etl_essentia.models import (
    AROUSAL_VALENCE,
    BINARY,
    LABELS,
    MODEL_VERSION,
    REGRESSION,
    SCORE_COLUMNS,
    Analysis,
    all_models,
    io_nodes,
    summarize,
)


def result(id_, artist, title, preview="https://cdn/p.mp3"):
    return {"id": id_, "artist": {"name": artist}, "title": title, "preview": preview}


# --- deezer ---------------------------------------------------------------------------

def test_search_query_quotes_fields_and_drops_inner_quotes():
    assert dz.search_query('Weird "Al" Yankovic', "Eat It") == 'artist:"Weird  Al  Yankovic" track:"Eat It"'


def test_pick_matches_by_normalized_artist_and_title():
    results = [result(1, "Massive Attack", "Teardrop (Remix)", ""), result(2, "Someone", "Teardrop"),
               result(3, "Massive Attack", "Teardrop (Remastered 2019)")]
    match = dz.pick(results, "Massive Attack", "Teardrop")
    assert match == dz.Match(deezer_id=3, preview_url="https://cdn/p.mp3")  # same song, with a preview


def test_pick_reports_a_match_without_preview_and_no_match():
    assert dz.pick([result(1, "Massive Attack", "Teardrop", "")], "Massive Attack", "Teardrop").preview_url == ""
    assert dz.pick([result(2, "Someone", "Teardrop")], "Massive Attack", "Teardrop") is None


class FakeDeezer:
    def __init__(self, responses):
        self.responses = list(responses)
        self.pacer = dz.Pacer(1000)

    def _get(self, url):
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    search = dz.Deezer.search
    find = dz.Deezer.find


def test_search_retries_after_a_quota_error(monkeypatch):
    monkeypatch.setattr(dz.Pacer, "pause", lambda self, s: None)
    fake = FakeDeezer([b'{"error": {"code": 4, "message": "Quota limit exceeded"}}', b'{"data": [{"id": 1}]}'])
    assert fake.search("q") == [{"id": 1}]


def test_search_treats_no_data_as_no_results():
    assert FakeDeezer([b'{"error": {"code": 800}}']).search("q") == []


def body(*results):
    return json.dumps({"data": list(results)}).encode()


def test_find_falls_back_to_a_plain_query_when_the_field_query_misses():
    fake = FakeDeezer([body(), body(result(5, "Tulus", "Baru"))])
    assert fake.find("Tulus", "Baru") == dz.Match(5, "https://cdn/p.mp3")
    assert fake.responses == []


def test_find_keeps_a_field_match_without_preview_when_the_plain_query_finds_nothing():
    fake = FakeDeezer([body(result(5, "Tulus", "Baru", "")), body(result(6, "Other", "Baru"))])
    assert fake.find("Tulus", "Baru") == dz.Match(5, "")


def test_find_skips_the_fallback_after_a_field_match_with_preview():
    fake = FakeDeezer([body(result(5, "Tulus", "Baru")), body()])
    assert fake.find("Tulus", "Baru").deezer_id == 5
    assert len(fake.responses) == 1


def test_pacer_spaces_calls():
    pacer = dz.Pacer(50)
    start = time.monotonic()
    for _ in range(4):
        pacer.wait()
    assert time.monotonic() - start >= 3 / 50 * 0.9


# --- models ---------------------------------------------------------------------------

def fake_outputs():
    outputs, classes = {}, {}
    for model, positive in BINARY.values():
        classes[model] = ["other", positive]
        outputs[model] = np.array([0.3, 0.7])
    for model in REGRESSION.values():
        classes[model] = ["x"]
        outputs[model] = np.array([0.4])
    classes[AROUSAL_VALENCE] = ["valence", "arousal"]
    outputs[AROUSAL_VALENCE] = np.array([4.5, 6.0])
    for head in LABELS.values():
        classes[head.model] = [f"l{i}" for i in range(10)]
        outputs[head.model] = np.array([0.0, 0.9, 0.0, 0.2, 0.06, 0.0, 0.0, 0.5, 0.0, 0.0])
    return outputs, classes


def test_summarize_reads_each_class_by_name():
    outputs, classes = fake_outputs()
    a = summarize(outputs, classes, np.zeros(1280))
    assert set(a.scores) == set(SCORE_COLUMNS)
    assert a.scores["voice"] == 0.7 and a.scores["engagement"] == 0.4
    assert (a.scores["valence"], a.scores["arousal"]) == (4.5, 6.0)


def test_summarize_keeps_top_labels_above_each_floor():
    outputs, classes = fake_outputs()
    labels = summarize(outputs, classes, np.zeros(1280)).labels
    assert [lab for src, lab, _ in labels if src == "discogs"] == ["l1", "l7", "l3"]  # floor 0.1
    assert [lab for src, lab, _ in labels if src == "mood"] == ["l1", "l7", "l3", "l4"]  # floor 0.05


def test_io_nodes_come_from_metadata():
    meta = {"schema": {"inputs": [{"name": "model/Placeholder"}],
                       "outputs": [{"name": "model/dense/BiasAdd", "output_purpose": ""},
                                   {"name": "model/Softmax", "output_purpose": "predictions"}]}}
    assert io_nodes(meta) == ("model/Placeholder", "model/Softmax")


def test_every_model_is_listed_once():
    models = all_models()
    assert len(models) == len(set(models)) == 3 + len(BINARY) + len(REGRESSION) + len(LABELS)


# --- load -----------------------------------------------------------------------------

def test_artist_jobs_group_rows_and_subtract_analyzed_tracks():
    rows = [("t1", "A", "a", "x", 0), ("t2", "A", "a", "y", 0), ("t3", "B", "b", "z", 3)]
    jobs = artist_jobs(rows, per_artist=4)
    assert [[t.spotify_id for t in j.tracks] for j in jobs] == [["t1", "t2"], ["t3"]]
    assert [j.need for j in jobs] == [4, 1]


class StubDeezer:
    def __init__(self, matches):
        self.matches = matches
        self.looked_up = []

    def find(self, artist, title):
        self.looked_up.append(title)
        m = self.matches.get(title)
        if isinstance(m, Exception):
            raise m
        return m

    def download(self, url, dest):
        dest.write_bytes(b"mp3")


class ListQueue(list):
    put = list.append


def test_fetch_artist_stops_once_enough_previews_are_downloaded(tmp_path):
    deezer = StubDeezer({"x": None, "y": dz.Match(1, ""), "z": dz.Match(2, "u"), "w": dz.Match(3, "u")})
    tracks = [Track(f"t{t}", "A", "a", t) for t in ("x", "y", "z", "w", "v")]
    out = ListQueue()
    fetch_artist(deezer, type("Job", (), {"tracks": tracks, "need": 2})(), tmp_path, out)
    assert [f.status for f in out] == ["no_match", "no_preview", "ok", "ok"]
    assert deezer.looked_up == ["x", "y", "z", "w"]
    assert out[2].path.read_bytes() == b"mp3"


def test_fetch_track_turns_failures_into_error_rows(tmp_path):
    fetched = fetch_track(StubDeezer({"x": dz.DeezerError("search: retries exhausted")}),
                          Track("t1", "A", "a", "x"), tmp_path)
    assert fetched.status == "error" and "retries" in fetched.error


def test_row_of_a_miss_has_no_scores():
    r = row(Fetched(Track("t1", "A", "a", "x"), "no_match"), None)
    assert set(r) == set(ROW_COLUMNS)
    assert r["status"] == "no_match" and r["danceable"] is None and r["embedding"] is None


def test_row_of_an_analysis_has_scores_and_a_vector_literal():
    analysis = Analysis(scores=dict.fromkeys(SCORE_COLUMNS, 0.5), embedding=np.array([0.25, -1.0]))
    r = row(Fetched(Track("t1", "A", "a", "x"), "ok", 7), analysis)
    assert r["deezer_id"] == 7 and r["model_version"] == MODEL_VERSION
    assert r["relaxed"] == 0.5 and r["embedding"] == "[0.25,-1]"


def test_sql_names_every_column():
    assert all(f"%({c})s" in INSERT_SQL for c in ROW_COLUMNS)
    assert "%(embedding)s::vector" in INSERT_SQL
    assert "ON CONFLICT (spotify_id)" in INSERT_SQL
    for param in ("per_artist", "max_tries", "limit_artists", "variant_pattern"):
        assert f"%({param})s" in CANDIDATES_SQL


def test_variant_pattern_uses_postgres_word_boundaries():
    assert VARIANT_PATTERN.startswith(r"\m(") and VARIANT_PATTERN.endswith(r")\M")
    assert "|live|" in VARIANT_PATTERN and "|ao vivo|" in VARIANT_PATTERN
