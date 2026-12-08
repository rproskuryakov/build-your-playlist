import hmac
import logging
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

from . import apple_music, fixtures, spotify
from .config import settings
from .db import get_pool
from .embeddings import get_embedder
from .limits import DailyLimiter, LimitExceeded
from .prompt_parser import parse_prompt
from .schemas import (
    AppleMusicToken,
    PlaylistRequest,
    PlaylistResponse,
    ResolveRequest,
    ResolveResponse,
    SavePlaylistRequest,
    SavePlaylistResponse,
    Track,
)
from .search import playlist_tracks
from .track_rerank import get_text_encoder


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.track_rerank and not settings.use_fixtures:
        await run_in_threadpool(get_text_encoder)  # a few seconds: load it before the first search
    yield


log = logging.getLogger(__name__)

app = FastAPI(title="Build your playlist", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,  # the session cookie carries the Spotify login
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SessionMiddleware,
    secret_key=settings.session_secret,
    same_site="lax",
    https_only=settings.session_https_only,
    max_age=3600,
)


@app.middleware("http")
async def require_proxy_secret(request: Request, call_next):
    """With PROXY_SECRET set, /api/* answers only requests the Cloudflare Worker forwarded.

    /health stays open for the host's health check, which calls the backend directly.
    """
    if settings.proxy_secret and request.url.path.startswith("/api/"):
        sent = request.headers.get("x-proxy-secret", "")
        if not hmac.compare_digest(sent.encode(), settings.proxy_secret.encode()):
            return JSONResponse({"detail": "Forbidden"}, status_code=403)
    return await call_next(request)


def client_ip(request: Request) -> str:
    """The visitor's IP: from the Worker's X-Client-IP header when requests come through it
    (PROXY_SECRET set, so the header cannot be forged), else the connecting address."""
    if settings.proxy_secret and (ip := request.headers.get("x-client-ip")):
        return ip
    return request.client.host if request.client else "unknown"


playlist_limiter = DailyLimiter(settings.playlists_per_ip_per_day, settings.playlists_per_day)

LIMIT_MESSAGES = {
    "ip": "You've reached today's limit for playlists from this demo. Come back tomorrow.",
    "global": "The demo has reached its playlist limit for today. Come back tomorrow.",
}


def limit_playlists(request: Request) -> None:
    try:
        playlist_limiter.hit(client_ip(request))
    except LimitExceeded as e:
        raise HTTPException(
            429,
            detail={"message": LIMIT_MESSAGES[e.scope], "scope": e.scope},
            headers={"Retry-After": str(e.retry_after)},
        ) from None


shared_saves = DailyLimiter(settings.spotify_shared_saves_per_ip_per_day, settings.spotify_shared_saves_per_day)
shared_playlists = spotify.RecentPlaylists()
_shared_account: spotify.SharedAccount | None = None


def shared_account() -> spotify.SharedAccount:
    global _shared_account
    if not settings.spotify_shared_refresh_token:
        raise HTTPException(503, "Saving to Spotify is not configured: set SPOTIFY_SHARED_REFRESH_TOKEN.")
    if _shared_account is None:
        _shared_account = spotify.SharedAccount(settings.spotify_shared_refresh_token)
    return _shared_account


SAVE_LIMIT_MESSAGES = {
    "ip": "You've saved a lot of playlists today. Use Export, or come back tomorrow.",
    "global": "The demo has saved as many Spotify playlists as it can today. Use Export instead.",
}


def save_to_shared_account(req: SavePlaylistRequest, request: Request) -> SavePlaylistResponse:
    if url := shared_playlists.get(req.track_ids):
        return SavePlaylistResponse(url=url, shared=True)
    account = shared_account()
    try:
        shared_saves.hit(client_ip(request))
    except LimitExceeded as e:
        raise HTTPException(
            429,
            detail={"message": SAVE_LIMIT_MESSAGES[e.scope], "scope": e.scope},
            headers={"Retry-After": str(e.retry_after)},
        ) from None
    name = spotify.shared_playlist_name(req.track_ids)
    description = spotify.shared_playlist_description()
    for attempt in range(2):
        try:
            url = spotify.create_playlist(account.token(), name, description, req.track_ids, public=True)
            break
        except PermissionError:  # the access token was revoked early: get a new one once
            account.expire()
            if attempt:
                raise HTTPException(503, "Saving to Spotify is unavailable right now. Use Export.") from None
        except (spotify.SpotifyError, httpx.HTTPError) as e:
            log.warning("Shared Spotify save failed: %s", e)
            raise HTTPException(503, "Saving to Spotify is unavailable right now. Use Export.") from e
    shared_playlists.put(req.track_ids, url)
    return SavePlaylistResponse(url=url, shared=True)


@app.get("/health")
@app.get("/api/health")  # reachable through the Cloudflare Worker, which only forwards /api/*
def health() -> dict[str, str]:
    return {"status": "ok"}


def _track(row: dict) -> Track:
    return Track(
        spotify_id=row["spotify_id"],
        title=row["title"],
        artist=row["artist"],
        genre=row["genres"][0] if row["genres"] else None,
        spotify_url=f"https://open.spotify.com/track/{row['spotify_id']}",
        preview_url=row["preview_url"],
    )


Searcher = Callable[[str, int], list[dict]]


def get_searcher() -> Searcher:
    if settings.use_fixtures:
        return fixtures.search

    def run(prompt: str, limit: int) -> list[dict]:
        criteria = parse_prompt(prompt)  # before taking a connection: it waits on Gemini
        embedder = get_embedder() if settings.semantic_search else None
        text_encoder = get_text_encoder() if settings.track_rerank else None
        with get_pool().connection() as conn:
            return playlist_tracks(conn, prompt, criteria, limit, embedder, text_encoder)

    return run


@app.post(
    "/api/playlists",
    response_model=PlaylistResponse,
    response_model_by_alias=True,
    dependencies=[Depends(limit_playlists)],
)
def create_playlist(req: PlaylistRequest, search: Annotated[Searcher, Depends(get_searcher)]) -> PlaylistResponse:
    return PlaylistResponse(tracks=[_track(r) for r in search(req.prompt, req.limit)])


@app.get("/api/spotify/login")
def spotify_login(request: Request) -> RedirectResponse:
    if not settings.spotify_client_id:
        raise HTTPException(503, "Spotify is not configured: set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET.")
    state = spotify.new_state()
    request.session["spotify_state"] = state
    return RedirectResponse(spotify.authorize_url(state))


@app.get("/api/spotify/callback")
def spotify_callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    back = settings.frontend_url
    expected = request.session.pop("spotify_state", None)
    if error or not code or not expected or state != expected:
        return RedirectResponse(f"{back}?spotify=denied")
    try:
        token = spotify.exchange_code(code)
        spotify.check_access(token["access_token"])
    except spotify.NotAllowed:
        return RedirectResponse(f"{back}?spotify=not_allowed")
    except (spotify.SpotifyError, PermissionError, httpx.HTTPError):
        return RedirectResponse(f"{back}?spotify=error")
    request.session["spotify_token"] = token["access_token"]
    request.session["spotify_expires_at"] = time.time() + token.get("expires_in", 3600) - 30
    return RedirectResponse(f"{back}?spotify=connected")


@app.post("/api/spotify/playlists", response_model=SavePlaylistResponse)
def save_spotify_playlist(req: SavePlaylistRequest, request: Request) -> SavePlaylistResponse:
    if settings.spotify_save_mode == "shared":
        return save_to_shared_account(req, request)
    token = request.session.get("spotify_token")
    if not token or request.session.get("spotify_expires_at", 0) < time.time():
        # The frontend sends the user to login_url, then they come back and retry.
        raise HTTPException(401, detail={"message": "Log in to Spotify first.", "login_url": "/api/spotify/login"})
    try:
        url = spotify.create_playlist(token, req.name, req.description, req.track_ids)
    except PermissionError:
        request.session.pop("spotify_token", None)
        raise HTTPException(401, detail={"message": "Spotify session expired.", "login_url": "/api/spotify/login"}) from None
    except spotify.NotAllowed:
        raise HTTPException(403, detail={"message": spotify.NOT_ALLOWED_MESSAGE, "reason": "not_allowed"}) from None
    except (spotify.SpotifyError, httpx.HTTPError) as e:
        raise HTTPException(502, str(e)) from e
    return SavePlaylistResponse(url=url)


def _apple_token() -> str:
    try:
        return apple_music.developer_token()
    except apple_music.AppleMusicNotConfigured:
        raise HTTPException(
            503, "Apple Music is not configured: set APPLE_TEAM_ID, APPLE_KEY_ID and APPLE_PRIVATE_KEY."
        ) from None


@app.get("/api/apple-music/token", response_model=AppleMusicToken)
def apple_music_token() -> AppleMusicToken:
    return AppleMusicToken(token=_apple_token(), storefront=settings.apple_storefront)


@app.post("/api/apple-music/resolve", response_model=ResolveResponse, response_model_by_alias=True)
def apple_music_resolve(req: ResolveRequest) -> ResolveResponse:
    _apple_token()
    try:
        found = apple_music.resolve_songs([(t.title, t.artist) for t in req.tracks])
    except httpx.HTTPError as e:
        raise HTTPException(502, "Apple Music could not be reached.") from e
    ids = [i for i in found if i]
    return ResolveResponse(song_ids=ids, missing=len(found) - len(ids))
