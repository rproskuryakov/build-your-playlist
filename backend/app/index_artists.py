"""Describe and embed catalog artists: `uv run python -m app.index_artists`.

1. Gemini writes a description of each artist's sound (mood, energy, instruments, vocals,
   tempo, production, era, themes and listening contexts) from the profile facts in the
   `artists` table: genres, release years and titles, "fans also like", and, for the
   artists in the Million Song Dataset, the Last.fm tags listeners gave their songs
   (`artist_tags`, etl/etl_msd). It uses what it knows of the artist, and for one it does
   not know, only what those facts imply.
2. Each description is embedded (app/embeddings.py, artist_document). Semantic search
   ranks artists by these vectors and then samples their tracks.

Artists whose description came from another model or DESCRIPTION_VERSION are described
again, so bump the version after changing INSTRUCTIONS or FIELDS. Artists with listener
tags carry TAGGED_SUFFIX in their version, so they are described again when they gain tags. The run resumes where
it stopped. Describing 9.8k artists took about 12 minutes, mostly waiting on Gemini.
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
TAGGED_SUFFIX = "+tags"
MAX_TAGS = 10
# Tags about the listener, not the music.
NOISE_TAGS = {
    "favorites", "favourites", "favorite", "favourite", "seen live", "love at first listen",
    "awesome", "amazing", "cool", "good", "great", "best", "loved", "owned", "albums i own",
    "under 2000 listeners", "spotify", "check out", "to listen", "fun",
}
CONCURRENCY = 16  # Gemini calls in flight
CHUNK = 200  # artists described per transaction
MAX_ATTEMPTS = 8

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

INSTRUCTIONS = """\
You describe a music artist for a playlist search index. You are given the artist's name,
Spotify follower count, Every Noise genres, release years and titles, and similar artists.
Some artists also have listener tags: the Last.fm tags listeners gave their songs, most
common first. Tags are what listeners heard, so let them guide mood, energy and listening
contexts, but ignore tags that are not about the music.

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


def version(tagged: bool = False) -> str:
    return f"{settings.gemini_model}/{DESCRIPTION_VERSION}{TAGGED_SUFFIX if tagged else ''}"


def listener_tags(artist: dict) -> list[str]:
    """The artist's tags without ones about the listener or naming the artist itself."""
    name = artist["name"].casefold()
    return [
        t for t in artist.get("tags") or []
        if t not in NOISE_TAGS and t != name and "favorite" not in t and "favourite" not in t
    ][:MAX_TAGS]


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
        *([f"Listener tags: {', '.join(tags)}"] if (tags := listener_tags(artist)) else []),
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


# Twice MAX_TAGS, so that dropping noise tags still leaves enough.
ARTISTS_SQL = """
SELECT * FROM (
    SELECT a.spotify_id, a.name, a.followers, a.genres, a.first_year, a.last_year, a.releases,
           a.similar_artists, a.description_version,
           ARRAY(SELECT t.tag FROM artist_tags t WHERE t.spotify_id = a.spotify_id
                 ORDER BY t.weight DESC, t.tag LIMIT %(tag_limit)s) AS tags
    FROM artists a
) a
WHERE description_version IS DISTINCT FROM
      CASE WHEN cardinality(tags) > 0 THEN %(tagged_version)s ELSE %(version)s END
ORDER BY spotify_id
"""


def describe_all(conn) -> int:
    rows = conn.execute(
        ARTISTS_SQL, {"tag_limit": 2 * MAX_TAGS, "version": version(), "tagged_version": version(tagged=True)}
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
                [(Jsonb(d), version(tagged=bool(a["tags"])), a["spotify_id"]) for d, a in described],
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
