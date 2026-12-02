from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .schemas import PlaylistRequest, PlaylistResponse

app = FastAPI(title="Build your playlist")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/playlists", response_model=PlaylistResponse)
def create_playlist(req: PlaylistRequest) -> PlaylistResponse:
    # TODO: prompt -> genre criteria via AI, then query Postgres.
    return PlaylistResponse(tracks=[])
