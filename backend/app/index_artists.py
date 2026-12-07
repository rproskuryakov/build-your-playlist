"""Describe and embed catalog artists: `uv run python -m app.index_artists`.

1. Gemini writes a description of each artist's sound (mood, energy, instruments, vocals,
   tempo, production, era, themes and listening contexts) from the profile facts in the
   `artists` table: genres, release years and titles, "fans also like". It uses what it
   knows of the artist, and for one it does not know, only what those facts imply.
2. Each description is embedded (app/embeddings.py, artist_document). Semantic search
   ranks artists by these vectors and then samples their tracks.

Artists whose description came from another model or DESCRIPTION_VERSION are described
again, so bump the version after changing INSTRUCTIONS or FIELDS. The run resumes where
it stopped. About 8.4k artists take roughly half an hour, mostly waiting on Gemini.
"""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np
from pgvector.psycopg import register_vector
from psycopg import connect
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import settings
from .embeddings import RETRY_STATUSES, artist_document, get_embedder, retry_delay_s

log = logging.getLogger(__name__)

DESCRIPTION_VERSION = "v1"
CONCURRENCY = 16  # Gemini calls in flight
CHUNK = 200  # artists described per transaction
MAX_ATTEMPTS = 8

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

INSTRUCTIONS = """\
You describe a music artist for a playlist search index. You are given the artist's name,
Spotify follower count, Every Noise genres, release years and titles, and similar artists.

Describe the artist's typical sound in each field, in short plain phrases. If you know the
artist, use what you know. If you do not, infer only what the genres, release titles and
similar artists imply, and keep it general. Never invent facts such as song names,
collaborators or biography.

- subgenres: the specific styles they play (up to 5)
- mood: e.g. melancholic, euphoric, tense, dreamy, playful, aggressive, warm
- energy: low/medium/high, and how it moves (steady, driving, slow-building, danceable)
- instrumentation: the main instruments and sound sources
- vocals: instrumental or vocal; language(s); sung/rapped/spoken/whispered/choir; texture
- tempo_groove: tempo range and feel (e.g. "slow, swaying", "fast, syncopated")
- production: acoustic/electronic, lo-fi/polished, sparse/layered, intimate/spacious
- era_context: active decades, region, musical tradition
- themes_contexts: lyrical themes and listening situations (study, party, late night drive...)
"""

FIELDS = (
    "subgenres", "mood", "energy", "instrumentation", "vocals",
    "tempo_groove", "production", "era_context", "themes_contexts",
)

RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {f: {"type": "STRING"} for f in FIELDS},
    "required": list(FIELDS),
    "propertyOrdering": list(FIELDS),
}


def version() -> str:
    return f"{settings.gemini_model}/{DESCRIPTION_VERSION}"


def facts_text(artist: dict) -> str:
    """What Gemini is told about an artist."""
    years = "-".join(str(y) for y in dict.fromkeys((artist["first_year"], artist["last_year"])) if y) or "unknown"
    return "\n".join([
        f"Artist: {artist['name']}",
        f"Followers: {artist['followers'] if artist['followers'] is not None else 'unknown'}",
        f"Genres: {', '.join(artist['genres']) or 'unknown'}",
        f"Release years: {years}",
        f"Releases: {'; '.join(artist['releases']) or 'unknown'}",
        f"Similar artists: {', '.join(artist['similar_artists']) or 'unknown'}",
    ])


def request_body(artist: dict) -> dict:
    return {
        "systemInstruction": {"parts": [{"text": INSTRUCTIONS}]},
        "contents": [{"role": "user", "parts": [{"text": facts_text(artist)}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
            "temperature": 0.2,
        },
    }


def generate_json(client: httpx.Client, body: dict, model: str | None = None):
    """A generateContent call with a JSON response schema, parsed; waits out rate limits
    and dropped connections."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = client.post(
                API_URL.format(model=model or settings.gemini_model),
                headers={"x-goog-api-key": settings.gemini_api_key},
                json=body,
                timeout=60,
            )
        except httpx.TransportError:
            if attempt == MAX_ATTEMPTS:
                raise
            time.sleep(min(2.0**attempt, 60.0))
            continue
        if response.status_code not in RETRY_STATUSES or attempt == MAX_ATTEMPTS:
            break
        time.sleep(retry_delay_s(response, attempt))
    response.raise_for_status()
    return json.loads(response.json()["candidates"][0]["content"]["parts"][0]["text"])


def describe(client: httpx.Client, artist: dict) -> dict:
    """The description Gemini writes for an artist."""
    description = generate_json(client, request_body(artist))
    return {f: str(description.get(f, "")).strip() for f in FIELDS}


def describe_all(conn) -> int:
    rows = conn.execute(
        """SELECT spotify_id, name, followers, genres, first_year, last_year, releases, similar_artists
           FROM artists WHERE description_version IS DISTINCT FROM %s ORDER BY spotify_id""",
        (version(),),
    ).fetchall()
    log.info("%d artists to describe", len(rows))

    done = 0
    with httpx.Client() as client, ThreadPoolExecutor(CONCURRENCY) as pool:

        def attempt(artist: dict) -> dict | None:
            try:
                return describe(client, artist)
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
                log.warning("Could not describe %s: %s", artist["name"], exc)
                return None

        for start in range(0, len(rows), CHUNK):
            chunk = rows[start : start + CHUNK]
            described = [(d, a) for d, a in zip(pool.map(attempt, chunk), chunk, strict=True) if d]
            conn.cursor().executemany(
                """UPDATE artists SET description = %s, description_version = %s, embedding = NULL
                   WHERE spotify_id = %s""",
                [(Jsonb(d), version(), a["spotify_id"]) for d, a in described],
            )
            conn.commit()
            done += len(described)
            log.info("%d of %d described", done, len(rows))
    return done


def embed_all(conn) -> int:
    rows = conn.execute(
        "SELECT spotify_id, genres, description FROM artists WHERE description IS NOT NULL AND embedding IS NULL"
    ).fetchall()
    if not rows:
        return 0
    vectors = get_embedder().embed_documents([artist_document(r["genres"], r["description"]) for r in rows])
    conn.cursor().executemany(
        "UPDATE artists SET embedding = %s WHERE spotify_id = %s",
        [(np.asarray(v, dtype=np.float32), r["spotify_id"]) for v, r in zip(vectors, rows, strict=True)],
    )
    conn.commit()
    return len(rows)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per request otherwise
    if not settings.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY is not set")
    with connect(settings.database_url, row_factory=dict_row) as conn:
        register_vector(conn)
        described = describe_all(conn)
        embedded = embed_all(conn)
    print(f"Described {described} artists, embedded {embedded}")


if __name__ == "__main__":
    main()
