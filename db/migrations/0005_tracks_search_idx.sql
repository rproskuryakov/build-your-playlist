-- Prompt search (backend/app/search.py, search_by_criteria) samples tracks per artist.
CREATE INDEX tracks_artist_spotify_id_idx ON tracks (artist_spotify_id);
