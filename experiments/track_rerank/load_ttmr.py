"""Copy the experiment's TTMR++ track vectors (emb_ttmrpp.npz) into track_ttmr (migration 0011).

They cover the candidate tracks of the 42 eval prompts, so the backend's track reranking
(TRACK_RERANK=true) can be tried locally before the catalog is embedded.

    uv run python load_ttmr.py
"""

import numpy as np
from pgvector.psycopg import register_vector
from psycopg import connect

import common  # noqa: F401 -- puts the backend on the path
from common import DATA
from embed import load_vectors

from app.config import settings
from app.track_rerank import MODEL_VERSION

UPSERT_SQL = """
INSERT INTO track_ttmr (spotify_id, artist_spotify_id, embedding, model_version)
SELECT t.spotify_id, t.artist_spotify_id, v.embedding, %(model_version)s
FROM unnest(%(ids)s::text[], %(vectors)s::vector[]) AS v(spotify_id, embedding)
JOIN tracks t USING (spotify_id)
ON CONFLICT (spotify_id) DO UPDATE
SET embedding = EXCLUDED.embedding, model_version = EXCLUDED.model_version, embedded_at = now()
"""


def main() -> None:
    vectors = load_vectors(DATA / "emb_ttmrpp.npz")
    with connect(settings.database_url) as conn:
        register_vector(conn)
        n = conn.execute(UPSERT_SQL, {
            "ids": list(vectors),
            "vectors": [np.asarray(v, dtype=np.float32) for v in vectors.values()],
            "model_version": MODEL_VERSION,
        }).rowcount
    print(f"Loaded {n} of {len(vectors)} TTMR++ track vectors into track_ttmr")


if __name__ == "__main__":
    main()
