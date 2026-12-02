"""Spotify Web API: user login (Authorization Code flow) and playlist creation.

Creating a playlist acts on the user's account, so it needs their consent. The app's own
client id/secret alone are not enough.
"""

import base64
import secrets
from urllib.parse import urlencode

import httpx

from .config import settings

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = "playlist-modify-public playlist-modify-private"
BATCH = 100  # Spotify accepts at most 100 tracks per add request


class SpotifyError(Exception):
    pass


def new_state() -> str:
    return secrets.token_urlsafe(24)


def authorize_url(state: str) -> str:
    return AUTH_URL + "?" + urlencode(
        {
            "client_id": settings.spotify_client_id,
            "response_type": "code",
            "redirect_uri": settings.spotify_redirect_uri,
            "scope": SCOPES,
            "state": state,
        }
    )


def exchange_code(code: str, client: httpx.Client | None = None) -> dict:
    """Trade the login code for an access token. Returns Spotify's token response."""
    basic = base64.b64encode(f"{settings.spotify_client_id}:{settings.spotify_client_secret}".encode()).decode()
    with client or httpx.Client(timeout=10) as c:
        r = c.post(
            TOKEN_URL,
            headers={"Authorization": f"Basic {basic}"},
            data={"grant_type": "authorization_code", "code": code, "redirect_uri": settings.spotify_redirect_uri},
        )
    if r.status_code != 200:
        raise SpotifyError(f"Spotify rejected the login code ({r.status_code})")
    return r.json()


def create_playlist(
    token: str, name: str, description: str, track_ids: list[str], client: httpx.Client | None = None
) -> str:
    """Create a private playlist with the given tracks. Returns its open.spotify.com URL."""
    headers = {"Authorization": f"Bearer {token}"}
    with client or httpx.Client(timeout=15, headers=headers) as c:
        c.headers.update(headers)

        def call(method: str, path: str, **kw) -> dict:
            r = c.request(method, API + path, **kw)
            if r.status_code == 401:
                raise PermissionError("Spotify session expired")
            if r.status_code >= 400:
                raise SpotifyError(f"Spotify returned {r.status_code} for {method} {path}")
            return r.json() if r.content else {}

        user_id = call("GET", "/me")["id"]
        playlist = call(
            "POST", f"/users/{user_id}/playlists", json={"name": name, "description": description, "public": False}
        )
        uris = [f"spotify:track:{t}" for t in track_ids]
        for i in range(0, len(uris), BATCH):
            call("POST", f"/playlists/{playlist['id']}/tracks", json={"uris": uris[i : i + BATCH]})
        return playlist["external_urls"]["spotify"]
