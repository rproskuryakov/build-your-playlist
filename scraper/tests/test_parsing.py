from pathlib import Path

from scrapy.http import HtmlResponse

from everynoise.parsing import page_genre, parse_artist_profile, parse_genre_page
from everynoise.spiders.wayback_download import KINDS

FIXTURES = Path(__file__).parent / "fixtures"


def response(name: str, url: str = "https://everynoise.com/x") -> HtmlResponse:
    return HtmlResponse(url, body=(FIXTURES / name).read_bytes(), encoding="utf-8")


def test_genre_page_lists_artists_and_skips_nearby_genres():
    r = response("genre_page.html")
    assert page_genre(r) == "shoegaze"
    tracks = parse_genre_page(r)
    assert [t["artist"] for t in tracks] == ["Cigarettes After Sex", "Mazzy Star"]
    first = tracks[0]
    assert first["spotify_id"] == "0yc6Gst2xkRu0eMLeRMGCX"  # the track, from playx()
    assert first["artist_spotify_id"] == "1QAJqy2dA3ihHBFIHRphZj"  # from the artistprofile link
    assert first["title"] == "Apocalypse"
    assert first["rank"] == 1 and first["x"] == 913 and first["font_size_pct"] == 160


def test_artist_profile_has_releases_and_tracks_without_the_summary_box():
    profile = parse_artist_profile(response("artist_profile_2022.html"))
    assert profile["spotify_id"] == "0330f2YRqWi70pEtIpM7Wk"
    assert profile["name"] == "Tête-À-Tête"
    assert profile["followers"] == 0
    [release] = profile["releases"]
    assert release["spotify_id"] == "3IvgPNDnSqXrpuNovLgpC2"
    assert release["type"] == "appears_on"
    assert release["release_date"] == "2010-04-13"
    assert [a["name"] for a in release["artists"]] == ["AC Slater", "Ninjasonik"]
    [track] = release["tracks"]
    assert track == {
        "spotify_id": "2d2ItH4M20Of4n5gsxRUm3",
        "title": "Take You (feat. Ninjasonik) - Tête-À-Tête Remix",
        "track_number": 7,
        "duration_s": 380,
        "preview_url": track["preview_url"],
    }


def test_artist_profile_returns_none_for_the_2024_browser_rendered_shell():
    shell = HtmlResponse("https://x", body=b"<html><body>artist loading...</body></html>", encoding="utf-8")
    assert parse_artist_profile(shell) is None


def test_capture_keys_accept_only_plain_pages():
    genres, artists = KINDS["genres"].key_re, KINDS["artists"].key_re
    assert genres.search("http://everynoise.com:80/engenremap-shoegaze.html").group(1) == "engenremap-shoegaze.html"
    assert genres.search("https://everynoise.com/engenremap.html").group(1) == "engenremap.html"
    assert not genres.search("https://everynoise.com/engenremap-shoegaze.html?x=1")
    aid = "0330f2YRqWi70pEtIpM7Wk"
    assert artists.search(f"https://everynoise.com/artistprofile.cgi?id={aid}").group(1) == aid
    assert not artists.search(f"https://everynoise.com/artistprofile.cgi?id={aid}&hide=album")
    assert not artists.search("https://everynoise.com/artistprofile.cgi?id=label%3AFoo")
