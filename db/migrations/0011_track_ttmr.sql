-- TTMR++ embeddings of tracks' 30-second Deezer previews, for the second stage of search:
-- the prompt's text embedding is compared with them to reorder the tracks of the best
-- artists (backend/app/track_rerank.py). TTMR++ puts text and audio in one 128-dim space;
-- vectors are L2-normalized, so cosine distance ranks them.
CREATE TABLE track_ttmr (
    spotify_id        text PRIMARY KEY REFERENCES tracks (spotify_id) ON DELETE CASCADE,
    artist_spotify_id text NOT NULL,
    embedding         vector(128) NOT NULL,
    model_version     text NOT NULL,
    embedded_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX track_ttmr_artist_idx ON track_ttmr (artist_spotify_id);
