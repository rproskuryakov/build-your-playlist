"""Spotify Web API: user login (Authorization Code flow) and playlist creation.

Creating a playlist acts on the user's account, so it needs their consent. The app's own
client id/secret alone are not enough.
"""

import base64
import hashlib
import logging
import secrets
import threading
import time
from collections import OrderedDict
from datetime import date
from urllib.parse import urlencode

import httpx

from .config import settings

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = "playlist-modify-public playlist-modify-private"
# The shared demo account also lists its own playlists, for app.spotify_cleanup.
SHARED_SCOPES = SCOPES + " playlist-read-private"

log = logging.getLogger(__name__)
BATCH = 100  # Spotify accepts at most 100 tracks per add request


class SpotifyError(Exception):
    pass


class NotAllowed(SpotifyError):
    """Spotify refuses this user: the app is in Development Mode and they are not on its
    allowlist (Spotify dashboard, User Management). Their login succeeds, then every API
    call answers 403."""


NOT_ALLOWED_MESSAGE = (
    "Saving to Spotify is open to invited accounts while this demo is in testing. "
    "Use the Spotify links on each track instead."
)


def _check(r: httpx.Response, what: str) -> None:
    if r.status_code == 401:
        raise PermissionError("Spotify session expired")
    if r.status_code == 403:
        raise NotAllowed(f"Spotify refused {what} (403)")
    if r.status_code >= 400:
        raise SpotifyError(f"Spotify returned {r.status_code} for {what}")


def check_access(token: str, client: httpx.Client | None = None) -> None:
    """Raise NotAllowed if Spotify will refuse this user's API calls. Called right after login."""
    with client or httpx.Client(timeout=10) as c:
        _check(c.get(API + "/me", headers={"Authorization": f"Bearer {token}"}), "GET /me")


def new_state() -> str:
    return secrets.token_urlsafe(24)


def _basic_auth() -> str:
    return base64.b64encode(f"{settings.spotify_client_id}:{settings.spotify_client_secret}".encode()).decode()


def authorize_url(state: str, scopes: str = SCOPES) -> str:
    return AUTH_URL + "?" + urlencode(
        {
            "client_id": settings.spotify_client_id,
            "response_type": "code",
            "redirect_uri": settings.spotify_redirect_uri,
            "scope": scopes,
            "state": state,
        }
    )


def exchange_code(code: str, client: httpx.Client | None = None) -> dict:
    """Trade the login code for an access token. Returns Spotify's token response."""
    with client or httpx.Client(timeout=10) as c:
        r = c.post(
            TOKEN_URL,
            headers={"Authorization": f"Basic {_basic_auth()}"},
            data={"grant_type": "authorization_code", "code": code, "redirect_uri": settings.spotify_redirect_uri},
        )
    if r.status_code != 200:
        raise SpotifyError(f"Spotify rejected the login code ({r.status_code})")
    return r.json()


def refresh_token(refresh: str, client: httpx.Client | None = None) -> dict:
    """Trade a refresh token for a new access token. Returns Spotify's token response,
    which may carry a new refresh_token that replaces the old one."""
    with client or httpx.Client(timeout=10) as c:
        r = c.post(
            TOKEN_URL,
            headers={"Authorization": f"Basic {_basic_auth()}"},
            data={"grant_type": "refresh_token", "refresh_token": refresh},
        )
    if r.status_code != 200:
        raise SpotifyError(f"Spotify refused the shared account's refresh token ({r.status_code})")
    return r.json()


def create_playlist(
    token: str,
    name: str,
    description: str,
    track_ids: list[str],
    client: httpx.Client | None = None,
    public: bool = False,
) -> str:
    """Create a playlist with the given tracks, private unless `public`. Returns its URL."""
    headers = {"Authorization": f"Bearer {token}"}
    with client or httpx.Client(timeout=15, headers=headers) as c:
        c.headers.update(headers)

        def call(method: str, path: str, **kw) -> dict:
            r = c.request(method, API + path, **kw)
            _check(r, f"{method} {path}")
            return r.json() if r.content else {}

        user_id = call("GET", "/me")["id"]
        playlist = call(
            "POST", f"/users/{user_id}/playlists", json={"name": name, "description": description, "public": public}
        )
        uris = [f"spotify:track:{t}" for t in track_ids]
        for i in range(0, len(uris), BATCH):
            call("POST", f"/playlists/{playlist['id']}/tracks", json={"uris": uris[i : i + BATCH]})
        return playlist["external_urls"]["spotify"]


# ---- Shared demo account ----------------------------------------------------------------
#
# In Development Mode Spotify serves at most 5 allowlisted users, so the demo saves into one
# dedicated account instead (SPOTIFY_SAVE_MODE=shared): it creates a public playlist there,
# and visitors save it to their own library with Spotify's "+" button. Its refresh token
# comes from scripts/spotify_shared_login.py.

SHARED_MARKER = "Made with Build your playlist on "  # + ISO date; app.spotify_cleanup reads it


class SharedAccount:
    """Access tokens for the shared account, refreshed shortly before they expire.

    Spotify may answer a refresh with a new refresh token. It is kept in memory only, so a
    restart goes back to SPOTIFY_SHARED_REFRESH_TOKEN; if Spotify has revoked that one,
    run scripts/spotify_shared_login.py again.
    """

    def __init__(self, refresh: str):
        self._refresh = refresh
        self._token = ""
        self._expires_at = 0.0
        self._lock = threading.Lock()

    def token(self, client: httpx.Client | None = None) -> str:
        with self._lock:
            if time.time() >= self._expires_at:
                got = refresh_token(self._refresh, client)
                self._token = got["access_token"]
                self._expires_at = time.time() + got.get("expires_in", 3600) - 60
                if got.get("refresh_token") and got["refresh_token"] != self._refresh:
                    log.warning("Spotify rotated the shared account's refresh token; update SPOTIFY_SHARED_REFRESH_TOKEN")
                    self._refresh = got["refresh_token"]
            return self._token

    def expire(self) -> None:
        with self._lock:
            self._expires_at = 0.0


def shared_playlist_name(track_ids: list[str]) -> str:
    """A neutral name: visitors' prompts are never published under the shared account."""
    return f"Build your playlist #{playlist_key(track_ids)[:6].upper()}"


def shared_playlist_description(today: date | None = None) -> str:
    return f"{SHARED_MARKER}{(today or date.today()).isoformat()}. Tap + to save it to your library."


def playlist_key(track_ids: list[str]) -> str:
    return hashlib.sha256(",".join(track_ids).encode()).hexdigest()


class RecentPlaylists:
    """Playlists the shared account already made, by track list, so saving the same playlist
    again reuses it instead of making another. In memory, the most recent `size` only."""

    def __init__(self, size: int = 2000):
        self.size = size
        self._urls: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, track_ids: list[str]) -> str | None:
        key = playlist_key(track_ids)
        with self._lock:
            if key in self._urls:
                self._urls.move_to_end(key)
                return self._urls[key]
        return None

    def put(self, track_ids: list[str], url: str) -> None:
        with self._lock:
            self._urls[playlist_key(track_ids)] = url
            while len(self._urls) > self.size:
                self._urls.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._urls.clear()
