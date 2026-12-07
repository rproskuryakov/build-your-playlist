-- The artists with tracks, with their genres: what artists named in a parsed prompt are
-- matched against (backend/app/matching.py). Refreshed by etl/etl_tracks after each load.
CREATE EXTENSION IF NOT EXISTS unaccent;

-- unaccent() is only STABLE because its dictionary could change; naming the dictionary
-- makes this wrapper safe to index. "Ásgeir" and "asgeir" both become "asgeir".
CREATE FUNCTION name_key(text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$ SELECT lower(public.unaccent('public.unaccent', $1)) $$;

CREATE MATERIALIZED VIEW track_artists AS
SELECT artist_spotify_id AS spotify_id,
       min(artist) AS name,
       name_key(min(artist)) AS key,
       min(genres) AS genres,  -- every track of an artist carries the artist's genres
       count(*)::integer AS track_count
FROM tracks
WHERE artist_spotify_id IS NOT NULL
GROUP BY artist_spotify_id;

CREATE UNIQUE INDEX track_artists_spotify_id_idx ON track_artists (spotify_id);
CREATE INDEX track_artists_key_idx ON track_artists (key);
CREATE INDEX track_artists_key_trgm_idx ON track_artists USING gist (key gist_trgm_ops);
