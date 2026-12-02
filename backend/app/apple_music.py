"""Apple Music: developer token for MusicKit JS, and matching tracks to catalog songs.

The playlist itself is created in the browser (MusicKit JS) with the user's own sign-in;
the backend only supplies the developer token and the song ids.
"""

import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import jwt

from .config import settings

API = "https://api.music.apple.com/v1"
TOKEN_TTL = 12 * 3600


class AppleMusicNotConfigured(Exception):
    pass


_cache: dict = {"token": None, "exp": 0.0}


def developer_token(now: float | None = None) -> str:
    if not (settings.apple_team_id and settings.apple_key_id and settings.apple_private_key):
        raise AppleMusicNotConfigured
    now = now if now is not None else time.time()
    if _cache["token"] and _cache["exp"] - 300 > now:
        return _cache["token"]
    key = settings.apple_private_key.replace("\\n", "\n")
    token = jwt.encode(
        {"iss": settings.apple_team_id, "iat": int(now), "exp": int(now) + TOKEN_TTL},
        key,
        algorithm="ES256",
        headers={"kid": settings.apple_key_id},
    )
    _cache.update(token=token, exp=now + TOKEN_TTL)
    return token


def _find_song(client: httpx.Client, term: str) -> str | None:
    r = client.get(
        f"{API}/catalog/{settings.apple_storefront}/search", params={"types": "songs", "limit": 1, "term": term}
    )
    if r.status_code != 200:
        return None
    songs = r.json().get("results", {}).get("songs", {}).get("data", [])
    return songs[0]["id"] if songs else None


def resolve_songs(tracks: list[tuple[str, str]], client: httpx.Client | None = None) -> list[str | None]:
    """Apple Music catalog song id for each (title, artist), or None if there is no match."""
    own = client is None
    client = client or httpx.Client(timeout=10, headers={"Authorization": f"Bearer {developer_token()}"})
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda t: _find_song(client, f"{t[1]} {t[0]}"), tracks))
    finally:
        if own:
            client.close()
