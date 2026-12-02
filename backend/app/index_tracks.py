"""Backfill embeddings for tracks that have none: `uv run python -m app.index_tracks`."""

import numpy as np
from pgvector.psycopg import register_vector
from psycopg import connect

from .config import settings
from .embeddings import get_embedder, track_document

BATCH = 64


def main() -> None:
    embedder = get_embedder()
    with connect(settings.database_url) as conn:
        register_vector(conn)
        total = 0
        while True:
            rows = conn.execute(
                "SELECT id, title, artist, genres FROM tracks WHERE embedding IS NULL ORDER BY id LIMIT %s", (BATCH,)
            ).fetchall()
            if not rows:
                break
            vectors = embedder.embed_documents([track_document(t, a, g) for _, t, a, g in rows])
            conn.cursor().executemany(
                "UPDATE tracks SET embedding = %s WHERE id = %s",
                [(np.asarray(v, dtype=np.float32), r[0]) for v, r in zip(vectors, rows, strict=True)],
            )
            conn.commit()
            total += len(rows)
        print(f"Embedded {total} tracks")


if __name__ == "__main__":
    main()
