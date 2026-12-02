from pydantic import BaseModel, Field


class PlaylistRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=1000)


class Track(BaseModel):
    title: str
    artist: str


class PlaylistResponse(BaseModel):
    tracks: list[Track]
