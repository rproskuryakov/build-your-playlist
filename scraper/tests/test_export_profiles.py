from pathlib import Path

from everynoise.export_profiles import profile_record

FIXTURES = Path(__file__).parent / "fixtures"


def test_profile_record_adds_the_snapshot_to_the_parsed_profile():
    body = (FIXTURES / "artist_profile_2023.html").read_bytes()
    record = profile_record(body, {"snapshot": "20231205120000", "source": "x"})
    assert record["name"] == "Van T.K." and record["snapshot"] == "20231205120000"
    assert record["genres"] == ["eurobeat", "super eurobeat"]
    assert record["releases"][0]["tracks"][0]["spotify_id"] == "13wAs86CihF4YG0m58O3Sr"


def test_profile_record_is_none_for_a_page_without_an_artist():
    assert profile_record(b"<html><body>artist loading...</body></html>", {}) is None
