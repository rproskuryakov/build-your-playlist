-- The artist of each track with MSD features, so search can score artists by tempo
-- (backend/app/search.py, tempo_fit) from this table alone instead of joining all of
-- tracks: about 30 ms instead of 900. Filled by etl/etl_msd.
ALTER TABLE track_features ADD COLUMN artist_spotify_id text;

UPDATE track_features f
SET artist_spotify_id = t.artist_spotify_id
FROM tracks t
WHERE t.spotify_id = f.spotify_id;

CREATE INDEX track_features_artist_tempo_idx ON track_features (artist_spotify_id, tempo);
