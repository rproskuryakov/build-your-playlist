-- One row per catalog artist, filled by etl/etl_tracks from the everynoise artist profiles.
-- The profile facts ground a Gemini-written description of the artist's sound
-- (backend/app/index_artists.py), whose embedding semantic search ranks artists by.
-- About 8k rows: an exact scan of the embeddings is fast enough, so there is no vector index.
CREATE TABLE artists (
    spotify_id          text PRIMARY KEY,
    name                text NOT NULL,
    followers           integer,
    genres              text[] NOT NULL DEFAULT '{}',
    first_year          integer,  -- of the artist's own releases (albums, singles, compilations)
    last_year           integer,
    releases            text[] NOT NULL DEFAULT '{}',  -- a few release titles, earliest first
    similar_artists     text[] NOT NULL DEFAULT '{}',  -- "fans also like" artist names
    description         jsonb,  -- mood, energy, instrumentation, vocals, ... (see index_artists.py)
    description_version text,   -- model and prompt version that wrote it
    embedding           vector(384),  -- of the description; same dimension as tracks.embedding
    updated_at          timestamptz NOT NULL DEFAULT now()
);
