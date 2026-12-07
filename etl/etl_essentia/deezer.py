"""Find a catalog track on Deezer and download its 30-second MP3 preview.

Deezer's public API needs no key and allows 50 requests per 5 seconds per IP. Lookups
are paced just below that (`requests_per_second`, 9 by default), however many threads
make them, and a "Quota limit exceeded" answer (error code 4, sent with
HTTP 200) pauses every lookup before retrying.

Preview links are signed and expire minutes after the search that returned them, so
each preview is downloaded right after its lookup. Previews come from Deezer's CDN,
which the API limit does not cover.

Deezer only returns tracks licensed in the caller's country, judged by IP
(https://api.deezer.com/infos). From Georgia, whole catalogs such as Linkin Park's and
Green Day's return nothing, so where the loader runs changes how many artists get tracks.
"""

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from etl_msd.keys import song_key

API_URL = "https://api.deezer.com/search"
QUOTA_ERROR = 4
NO_DATA_ERROR = 800
RETRIES = 5
TIMEOUT = 20  # seconds
USER_AGENT = "playlist-etl/0.1"


@dataclass
class Match:
    deezer_id: int
    preview_url: str  # empty when Deezer has the track but no preview


class DeezerError(Exception):
    """A lookup or download that still failed after its retries."""


class Pacer:
    """Spaces calls at least 1/rate seconds apart, across threads, and pauses them all on demand."""

    def __init__(self, rate: float):
        self.interval = 1 / rate
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self.interval
        time.sleep(max(0.0, start - now))

    def pause(self, seconds: float) -> None:
        with self._lock:
            self._next = max(self._next, time.monotonic() + seconds)


def search_query(artist: str, title: str) -> str:
    """An advanced Deezer query for one song; double quotes would end the quoted fields early."""
    clean = lambda s: s.replace('"', " ").strip()
    return f'artist:"{clean(artist)}" track:"{clean(title)}"'


def plain_query(artist: str, title: str) -> str:
    """The fallback query: artist and title as free text."""
    return f"{artist} {title}".replace('"', " ")


def pick(results: list[dict], artist: str, title: str) -> Match | None:
    """The first result that is the same song by `song_key`, preferring one with a preview."""
    key = song_key(artist, title)
    same = [r for r in results if song_key(r.get("artist", {}).get("name", ""), r.get("title", "")) == key]
    if not same:
        return None
    best = next((r for r in same if r.get("preview")), same[0])
    return Match(deezer_id=int(best["id"]), preview_url=best.get("preview") or "")


class Deezer:
    def __init__(self, requests_per_second: float = 9.0):
        self.pacer = Pacer(requests_per_second)

    def _get(self, url: str) -> bytes:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return response.read()

    def search(self, query: str, limit: int = 10) -> list[dict]:
        url = API_URL + "?" + urllib.parse.urlencode({"q": query, "limit": limit})
        for attempt in range(RETRIES):
            self.pacer.wait()
            try:
                body = json.loads(self._get(url))
            except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
                if isinstance(exc, urllib.error.HTTPError) and exc.code < 500 and exc.code != 429:
                    raise DeezerError(f"search: HTTP {exc.code}") from exc
                self.pacer.pause(2 ** attempt)
                continue
            error = body.get("error")
            if not error:
                return body.get("data") or []
            if error.get("code") == NO_DATA_ERROR:
                return []
            if error.get("code") == QUOTA_ERROR:
                self.pacer.pause(5 * (attempt + 1))
                continue
            raise DeezerError(f"search: {error}")
        raise DeezerError("search: retries exhausted")

    def find(self, artist: str, title: str) -> Match | None:
        """The song with a preview if Deezer has one, else the song without, else None.

        The field query (`search_query`) is tried first. It returns nothing for many songs
        that a plain query finds: on a sample of 60 misses, the plain query found 25 with a
        preview. Its results are looser, so it fetches more of them.
        """
        first = pick(self.search(search_query(artist, title)), artist, title)
        if first and first.preview_url:
            return first
        return pick(self.search(plain_query(artist, title), limit=25), artist, title) or first

    def download(self, url: str, dest: Path) -> None:
        for attempt in range(RETRIES):
            try:
                dest.write_bytes(self._get(url))
                return
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if isinstance(exc, urllib.error.HTTPError) and exc.code < 500:
                    raise DeezerError(f"preview: HTTP {exc.code}") from exc  # e.g. an expired link
                time.sleep(2 ** attempt)
        raise DeezerError("preview: retries exhausted")
