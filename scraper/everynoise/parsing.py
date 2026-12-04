"""Parsing shared by the everynoise spiders.

The genre map and the per-genre pages use the same markup: one clickable div per
entry, whose `onclick="playx(<spotify track id>, <label>, this)"` plays an example
track, whose `title` is `e.g. <artist> "<track>"`, and whose inline style places
it on the map.
"""

import re

PLAYX_RE = re.compile(r'playx\("([^"]+)",\s*"([^"]*)"')
EXAMPLE_RE = re.compile(r'^e\.g\. (?P<artist>.*?) "(?P<track>.*)"$')
TITLE_RE = re.compile(r"^Every Noise at Once - (?P<genre>.+)$")
ARTIST_ID_RE = re.compile(r"artistprofile\.(?:cgi|html)\?id=([0-9A-Za-z]{22})")


def _px(style: str, prop: str) -> int | None:
    m = re.search(rf"{prop}:\s*(\d+)px", style)
    return int(m.group(1)) if m else None


def parse_entry(div) -> dict | None:
    """Fields common to every map entry, or None if the div plays nothing."""
    m = PLAYX_RE.search(div.attrib.get("onclick", ""))
    if not m:
        return None
    style = div.attrib.get("style", "")
    ex = EXAMPLE_RE.match(div.attrib.get("title", ""))
    size = re.search(r"font-size:\s*(\d+)%", style)
    color = re.search(r"color:\s*(#[0-9a-fA-F]{3,6})", style)
    return {
        "track_spotify_id": m.group(1),
        "label": m.group(2),
        "example_artist": ex["artist"] if ex else None,
        "example_track": ex["track"] if ex else None,
        "preview_url": div.attrib.get("preview_url"),
        "href": div.css("a.navlink::attr(href)").get(),
        "x": _px(style, "left"),
        "y": _px(style, "top"),
        "font_size_pct": int(size.group(1)) if size else None,
        "color": color.group(1) if color else None,
    }


def page_genre(response) -> str | None:
    """The genre a genre page is about, from its <title>."""
    m = TITLE_RE.match((response.css("title::text").get() or "").strip())
    return m["genre"] if m else None


def parse_genre_page(response) -> list[dict]:
    """One dict per artist on a genre page (`engenremap-<genre>.html`), in page order.

    Artists are `div.genre.scanme`; the plain `div.genre` entries are the panel of
    nearby genres and are skipped.
    """
    tracks = []
    for rank, div in enumerate(response.css("div.genre.scanme"), start=1):
        entry = parse_entry(div)
        artist_id = ARTIST_ID_RE.search(entry["href"] or "") if entry else None
        if not entry or not artist_id or not entry["example_track"]:
            continue
        tracks.append(
            {
                "spotify_id": entry["track_spotify_id"],
                "title": entry["example_track"],
                "artist": entry["label"],
                "artist_spotify_id": artist_id.group(1),
                "preview_url": entry["preview_url"],
                "rank": rank,
                "x": entry["x"],
                "y": entry["y"],
                "font_size_pct": entry["font_size_pct"],
                "color": entry["color"],
            }
        )
    return tracks


ARTIST_HREF_RE = re.compile(r"spotify:artist:([0-9A-Za-z]{22})")
PROFILE_ID_RE = re.compile(r"[?&]id=([0-9A-Za-z]{22})")
FOLLOWERS_RE = re.compile(r"^([\d,]+)\s+followers?$")
RELEASE_TYPES = ("album", "single", "compilation", "appears_on")


def _duration_s(text: str | None) -> int | None:
    parts = (text or "").strip().split(":")
    if not all(p.isdigit() for p in parts) or not 2 <= len(parts) <= 3:
        return None
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + int(p)
    return seconds


def parse_artist_profile(response) -> dict | None:
    """The artist and their discography from a server-rendered `artistprofile.cgi` page
    (captures up to 2023), or None if the page has no artist.

    Each release lists only the tracks this artist is on; for `appears_on` releases that
    is usually a subset of the album.
    """
    cell = response.css("td.discocell")
    href = cell.css("div.title a::attr(href)").get() or ""
    m = ARTIST_HREF_RE.search(href)
    if not m:
        return None
    followers = None
    for note in cell.css("div.note::text").getall():
        if fm := FOLLOWERS_RE.match(note.strip()):
            followers = int(fm.group(1).replace(",", ""))
            break
    releases = []
    for box in cell.css("div.albumbox"):
        classes = box.attrib.get("class", "").split()
        kind = next((c for c in classes if c in RELEASE_TYPES), None)
        if not kind:  # the "all tracks" summary box repeats tracks from the releases
            continue
        date_span = box.css("div.note span")
        tracks = []
        for row in box.css("tr.trackrow"):
            play = row.css("td.play")
            track_id = play.attrib.get("trackid")
            if not track_id:
                continue
            number = row.css("td.stat::text").get()
            tracks.append(
                {
                    "spotify_id": track_id,
                    "title": row.css("a[href^='spotify:track:']::text").get(),
                    "track_number": int(number) if number and number.strip().isdigit() else None,
                    "duration_s": _duration_s(play.css("::text").get()),
                    "preview_url": play.attrib.get("preview_url"),
                }
            )
        releases.append(
            {
                "spotify_id": box.attrib.get("id"),
                "type": kind,
                "title": box.css(f"a.{kind}title::text").get(),
                "artists": [
                    {"spotify_id": am.group(1), "name": a.css("::text").get()}
                    for a in box.css(f"a.{kind}artist")
                    if (am := PROFILE_ID_RE.search(a.attrib.get("href", "")))
                ],
                "release_date": date_span.css("::text").get(),
                "copyright": date_span.attrib.get("title"),
                "tracks": tracks,
            }
        )
    related = []
    for box in response.css("td.falcell div.falbox"):
        rm = PROFILE_ID_RE.search(box.css("div.falname a::attr(href)").get() or "")
        if not rm:
            continue
        fm = FOLLOWERS_RE.match((box.css("div.note::text").get() or "").strip())
        related.append(
            {
                "spotify_id": rm.group(1),
                "name": box.css("div.falname a::text").get(),
                "followers": int(fm.group(1).replace(",", "")) if fm else None,
                "genres": box.css("div.genres a::text").getall(),
            }
        )
    return {
        "spotify_id": m.group(1),
        "name": cell.css("div.title a::text").get(),
        "followers": followers,
        "genres": cell.css("div.genres a::text").getall(),
        "releases": releases,
        "fans_also_like": related,
    }
