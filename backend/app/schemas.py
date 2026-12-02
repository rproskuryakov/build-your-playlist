from pydantic import BaseModel, ConfigDict, Field


class PlaylistRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=30, ge=1, le=100)


class Track(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    # camelCase on the wire to match the frontend's Track type.
    spotify_id: str = Field(serialization_alias="spotifyId")
    title: str
    artist: str
    genre: str | None = None
    spotify_url: str = Field(serialization_alias="spotifyUrl")
    preview_url: str | None = Field(default=None, serialization_alias="previewUrl")


class PlaylistResponse(BaseModel):
    tracks: list[Track]


class SavePlaylistRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=300)
    track_ids: list[str] = Field(min_length=1, max_length=500)


class SavePlaylistResponse(BaseModel):
    url: str


class TrackRef(BaseModel):
    title: str = Field(max_length=300)
    artist: str = Field(max_length=300)


class ResolveRequest(BaseModel):
    tracks: list[TrackRef] = Field(min_length=1, max_length=100)


class ResolveResponse(BaseModel):
    song_ids: list[str] = Field(serialization_alias="songIds")
    missing: int


class AppleMusicToken(BaseModel):
    token: str
    storefront: str
