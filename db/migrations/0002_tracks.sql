-- Tracks with metadata, searched by the backend with hybrid (lexical + vector) search.
-- The embedding dimension (384) must match EMBEDDING_DIM / the model in backend/app/embeddings.py.
CREATE EXTENSION IF NOT EXISTS vector;

-- array_to_string is only STABLE, which generated columns reject; this wrapper is safe for text[].
CREATE FUNCTION immutable_array_to_string(text[], text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT array_to_string($1, $2) $$;

CREATE TABLE tracks (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    spotify_id       text NOT NULL UNIQUE,
    title            text NOT NULL,
    artist           text NOT NULL,
    artist_spotify_id text,
    genres           text[] NOT NULL DEFAULT '{}',
    preview_url      text,
    popularity       integer,
    embedding        vector(384),
    search_tsv       tsvector GENERATED ALWAYS AS (
        to_tsvector('english',
            coalesce(title, '') || ' ' || coalesce(artist, '') || ' ' ||
            coalesce(immutable_array_to_string(genres, ' '), ''))
    ) STORED,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX tracks_search_tsv_idx ON tracks USING gin (search_tsv);
CREATE INDEX tracks_embedding_idx ON tracks USING hnsw (embedding vector_cosine_ops);
