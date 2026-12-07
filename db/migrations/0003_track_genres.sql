-- The genre names that tag tracks, with how many tracks carry each: the vocabulary that
-- genres from a parsed prompt are matched against (backend/app/matching.py).
-- Refreshed by etl/etl_tracks after each load.
CREATE MATERIALIZED VIEW track_genres AS
SELECT name, count(*)::integer AS track_count
FROM tracks, unnest(genres) AS name
GROUP BY name;

CREATE UNIQUE INDEX track_genres_name_idx ON track_genres (name);  -- for REFRESH ... CONCURRENTLY
CREATE INDEX track_genres_name_trgm_idx ON track_genres USING gist (name gist_trgm_ops);
