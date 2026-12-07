-- Semantic search ranks artists by their description embeddings (artists.embedding,
-- migration 0006) and samples their tracks, so tracks need no vectors of their own.
DROP INDEX IF EXISTS tracks_embedding_idx;
ALTER TABLE tracks DROP COLUMN embedding;
