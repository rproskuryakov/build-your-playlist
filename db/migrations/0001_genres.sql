CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Genres scraped from everynoise.com. Written by scraper/, read by backend/.
CREATE TABLE genres (
    id             integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name           text        NOT NULL UNIQUE,
    spotify_id     text,
    example_artist text,
    example_track  text,
    preview_url    text,
    -- Position on the genre map: nearby genres sound similar.
    x              integer,
    y              integer,
    -- Rendered size on the map, a rough popularity proxy.
    font_size_pct  integer,
    color          text,
    scraped_at     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX genres_name_trgm_idx ON genres USING gin (name gin_trgm_ops);
