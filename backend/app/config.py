from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    # Reads backend/.env, then the repo-root .env (later files win).
    model_config = SettingsConfigDict(env_file=(".env", ROOT / ".env"), extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/playlist"
    cors_origins: list[str] = ["http://localhost:4321"]
    frontend_url: str = "http://localhost:4321"

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384  # keep in step with vector(384) in db/migrations/0002_tracks.sql

    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_redirect_uri: str = "http://localhost:8000/api/spotify/callback"

    # Apple Music: from an Apple Developer account (Media ID + private key for MusicKit).
    apple_team_id: str = ""
    apple_key_id: str = ""
    apple_private_key: str = ""  # contents of the .p8 file; literal "\\n" sequences are accepted
    apple_storefront: str = "us"

    # Signs the session cookie that holds the user's Spotify token. Change outside dev.
    session_secret: str = "dev-only-change-me"


settings = Settings()
