"""Backfill embeddings for tracks that have none: `uv run python -m app.index_tracks`."""

import logging

import numpy as np
from pgvector.psycopg import register_vector
from psycopg import connect

from .config import settings
from .embeddings import get_embedder, track_document

BATCH = 2000  # per transaction; embed_documents sends it as concurrent requests of 100


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per request otherwise
    embedder = get_embedder()
    with connect(settings.database_url) as conn:
        register_vector(conn)
        total = last_id = 0
        while True:
            # Page by id rather than rescanning from the start: the table can hold millions of rows.
            rows = conn.execute(
                "SELECT id, title, artist, genres FROM tracks WHERE embedding IS NULL AND id > %s ORDER BY id LIMIT %s",
                (last_id, BATCH),
            ).fetchall()
            if not rows:
                break
            last_id = rows[-1][0]
            vectors = embedder.embed_documents([track_document(t, a, g) for _, t, a, g in rows])
            conn.cursor().executemany(
                "UPDATE tracks SET embedding = %s WHERE id = %s",
                [(np.asarray(v, dtype=np.float32), r[0]) for v, r in zip(vectors, rows, strict=True)],
            )
            conn.commit()
            total += len(rows)
            print(f"  {total} embedded", flush=True)
        print(f"Embedded {total} tracks")


if __name__ == "__main__":
    main()
