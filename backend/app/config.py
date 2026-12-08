from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Reads backend/.env, then the repo-root .env (later files win).
    model_config = SettingsConfigDict(env_file=(".env", ROOT / ".env"), extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/playlist"
    # Serve playlists from app/fixtures_data.json instead of Postgres. For development.
    use_fixtures: bool = False
    # Spotify only accepts 127.0.0.1 (not "localhost") as a local redirect URI, and the session
    # cookie must stay on one host, so local development runs everything on 127.0.0.1.
    cors_origins: list[str] = ["http://127.0.0.1:4321", "http://localhost:4321"]
    frontend_url: str = "http://127.0.0.1:4321"

    # Gemini turns the prompt into genres, artists and moods (app/prompt_parser.py).
    # Without a key, /api/playlists falls back to full-text search on the prompt.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_s: float = 15.0

    # On: artists are also ranked by how close their description is to the prompt, which
    # needs artists described and embedded by app.index_artists, and embeds each prompt.
    semantic_search: bool = False
    # Gemini embedding model (uses GEMINI_API_KEY); see app/embeddings.py before changing it.
    gemini_embedding_model: str = "gemini-embedding-2"
    # Gemini's per-minute embedding quota (each text counts) is 3000 on Tier 1, 100 on the free tier.
    gemini_embedding_texts_per_minute: int = 2900  # a little under the quota
    embedding_dim: int = 384  # keep in step with vector(384) in db/migrations/0006_artists.sql

    # On: the best artists' tracks are reordered by how close their preview's TTMR++
    # embedding (track_ttmr) is to the prompt's (app/track_rerank.py). Needs the `rerank`
    # dependency group and the text tower exported to ttmr_text_dir.
    track_rerank: bool = False
    ttmr_text_dir: str = str(ROOT / "backend" / "models" / "ttmr_text")

    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_redirect_uri: str = "http://127.0.0.1:8000/api/spotify/callback"
    # "user": each visitor logs in and the playlist is made in their account. Development Mode
    # allows only 5 allowlisted users, so the public demo uses "shared": playlists are made,
    # public, in one dedicated account, and visitors save them with Spotify's "+" button.
    spotify_save_mode: Literal["user", "shared"] = "user"
    # The shared account's refresh token, from `uv run python -m scripts.spotify_shared_login`.
    spotify_shared_refresh_token: str = ""
    # Playlists the shared account makes per visitor IP per UTC day, and in total (0 = no cap).
    # Saving a track list again reuses its playlist and is not counted.
    spotify_shared_saves_per_ip_per_day: int = 20
    spotify_shared_saves_per_day: int = 300
    # app.spotify_cleanup removes the shared account's playlists older than this.
    spotify_shared_keep_days: int = 30

    # Apple Music: from an Apple Developer account (Media ID + private key for MusicKit).
    apple_team_id: str = ""
    apple_key_id: str = ""
    apple_private_key: str = ""  # contents of the .p8 file; literal "\\n" sequences are accepted
    apple_storefront: str = "us"

    # Shared with the Cloudflare Worker, which sends it as X-Proxy-Secret on every /api/*
    # request. When set, /api/* requests without it are refused, so the Worker's rate limit
    # cannot be bypassed by calling the backend directly, and the client IP is read from the
    # Worker's X-Client-IP header. Leave empty in local development.
    proxy_secret: str = ""
    # Playlists per client IP per UTC day, and for the whole site per day (0 turns a cap off).
    # Bursts are limited per minute by the Worker (wrangler.jsonc).
    playlists_per_ip_per_day: int = 100
    playlists_per_day: int = 3000

    # Signs the session cookie that holds the user's Spotify token. Change outside dev.
    session_secret: str = "dev-only-change-me"
    session_https_only: bool = False  # set true in production (served over HTTPS)


settings = Settings()
