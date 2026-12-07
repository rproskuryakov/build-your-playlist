"""Load tracks from the parsed everynoise artist profiles into the Postgres `tracks` table.

The input is `everynoise/parsed/artist_profiles.jsonl.gz` (written by
`scraper/everynoise/export_profiles.py`): one artist per line with genres and releases.
Each track is credited to the profile's artist and tagged with that artist's genres.

- `appears_on` releases are skipped: their tracks belong to another artist, and the
  profile does not say which one per track.
- Within one artist, a song released more than once (single, then album, then
  compilation) is kept once, from its earliest release.
- A track id seen under several artists keeps the first artist read.

Each artist with tracks also gets a row in `artists`: the profile facts (genres, release
years and titles, "fans also like") that ground the description `app.index_artists` (in
backend/) writes. When those facts change, the description and its embedding are cleared.

Rows are upserted on `spotify_id`. When a track's title, artist or genres change, its
embedding is cleared so `app.index_tracks` (in backend/) recomputes it. The
`track_genres` and `track_artists` views are refreshed afterwards.

    uv run python -m etl_tracks.load                     # read the file from R2
    uv run python -m etl_tracks.load --file profiles.jsonl.gz
"""

import argparse
import gzip
import json
import os
import re
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path

import psycopg
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
R2_KEY = "everynoise/parsed/artist_profiles.jsonl.gz"
RELEASE_ORDER = {"album": 0, "single": 1, "compilation": 2}  # tie-break on equal release dates

# Must match the columns in db/migrations/0002_tracks.sql that the loader fills.
COLUMNS = ("spotify_id", "title", "artist", "artist_spotify_id", "genres", "preview_url")

STAGE_SQL = """
CREATE TEMP TABLE tracks_stage (
    spotify_id text, title text, artist text, artist_spotify_id text, genres text[], preview_url text
) ON COMMIT DROP
"""

ARTIST_COLUMNS = ("spotify_id", "name", "followers", "genres", "first_year", "last_year", "releases", "similar_artists")
MAX_RELEASES = MAX_SIMILAR = 8  # enough to ground a description, short enough for a prompt

ARTIST_STAGE_SQL = """
CREATE TEMP TABLE artists_stage (
    spotify_id text, name text, followers integer, genres text[], first_year integer,
    last_year integer, releases text[], similar_artists text[]
) ON COMMIT DROP
"""

# Followers change on every scrape without changing the sound, so they do not clear the description.
FACTS = ("name", "genres", "first_year", "last_year", "releases", "similar_artists")
FACTS_CHANGED = (
    f"({', '.join(f'artists.{c}' for c in FACTS)}) IS DISTINCT FROM ({', '.join(f'EXCLUDED.{c}' for c in FACTS)})"
)
ARTIST_UPSERT_SQL = f"""
INSERT INTO artists ({", ".join(ARTIST_COLUMNS)})
SELECT DISTINCT ON (spotify_id) {", ".join(ARTIST_COLUMNS)} FROM artists_stage ORDER BY spotify_id
ON CONFLICT (spotify_id) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in ARTIST_COLUMNS if c != "spotify_id")},
    updated_at = now(),
    {", ".join(f"{c} = CASE WHEN {FACTS_CHANGED} THEN NULL ELSE artists.{c} END"
               for c in ("description", "description_version", "embedding"))}
"""

UPSERT_SQL = f"""
INSERT INTO tracks ({", ".join(COLUMNS)})
SELECT DISTINCT ON (spotify_id) {", ".join(COLUMNS)} FROM tracks_stage ORDER BY spotify_id
ON CONFLICT (spotify_id) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS if c != "spotify_id")},
    embedding = CASE
        WHEN (tracks.title, tracks.artist, tracks.genres)
             IS DISTINCT FROM (EXCLUDED.title, EXCLUDED.artist, EXCLUDED.genres)
        THEN NULL ELSE tracks.embedding END
"""


class Settings(BaseSettings):
    # etl/.env, then the repo-root .env (which holds the R2_* credentials).
    model_config = SettingsConfigDict(env_file=(".env", ROOT / ".env"), extra="ignore")

    database_url: str = "postgresql://postgres:postgres@localhost:5432/playlist"


def _song_key(title: str) -> str:
    return re.sub(r"\s+", " ", title).strip().casefold()


def own_releases(profile: dict) -> list[dict]:
    """Albums, singles and compilations (not appears_on), earliest first."""
    return sorted(
        (r for r in profile.get("releases", []) if r.get("type") in RELEASE_ORDER),
        key=lambda r: (r.get("release_date") or "9999", RELEASE_ORDER[r["type"]]),
    )


def artist_row(profile: dict) -> dict:
    """The facts about an artist that ground its description."""
    releases = own_releases(profile)
    years = sorted(int(r["release_date"][:4]) for r in releases if (r.get("release_date") or "")[:4].isdigit())
    titles = list(dict.fromkeys(r["title"] for r in releases if r.get("title")))
    similar = [a["name"] for a in profile.get("fans_also_like") or [] if a.get("name")]
    return {
        "spotify_id": profile["spotify_id"],
        "name": profile["name"],
        "followers": profile.get("followers"),
        "genres": profile.get("genres") or [],
        "first_year": years[0] if years else None,
        "last_year": years[-1] if years else None,
        "releases": titles[:MAX_RELEASES],
        "similar_artists": similar[:MAX_SIMILAR],
    }


def artist_tracks(profile: dict) -> Iterator[dict]:
    """The profile artist's own tracks, one per song, earliest release first."""
    releases = own_releases(profile)
    seen: set[str] = set()
    for release in releases:
        for track in release.get("tracks", []):
            if not track.get("spotify_id") or not track.get("title"):
                continue
            key = _song_key(track["title"])
            if key in seen:
                continue
            seen.add(key)
            yield {
                "spotify_id": track["spotify_id"],
                "title": track["title"],
                "artist": profile["name"],
                "artist_spotify_id": profile.get("spotify_id"),
                "genres": profile.get("genres") or [],
                "preview_url": track.get("preview_url"),
            }


def read_rows(lines: Iterable[str], artists: list[dict] | None = None) -> Iterator[dict]:
    """Track rows; the row of each artist with tracks is appended to `artists` on the way."""
    seen: set[str] = set()
    for line in lines:
        profile = json.loads(line)
        if not profile.get("name"):
            continue
        tracks = list(artist_tracks(profile))
        if tracks and artists is not None and profile.get("spotify_id"):
            artists.append(artist_row(profile))
        for row in tracks:
            if row["spotify_id"] not in seen:
                seen.add(row["spotify_id"])
                yield row


def load(conn, rows: Iterable[dict], artists: list[dict] | None = None) -> int:
    """Upsert the tracks, then the artists. `artists` may fill up while `rows` is read."""
    n = 0
    with conn.cursor() as cur:
        cur.execute(STAGE_SQL)
        with cur.copy(f"COPY tracks_stage ({', '.join(COLUMNS)}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row([row[c] for c in COLUMNS])
                n += 1
        cur.execute(UPSERT_SQL)
        if artists:
            cur.execute(ARTIST_STAGE_SQL)
            with cur.copy(f"COPY artists_stage ({', '.join(ARTIST_COLUMNS)}) FROM STDIN") as copy:
                for artist in artists:
                    copy.write_row([artist[c] for c in ARTIST_COLUMNS])
            cur.execute(ARTIST_UPSERT_SQL)
        # The genres and artists the backend matches prompts against (migrations 0003, 0004).
        cur.execute("REFRESH MATERIALIZED VIEW track_genres")
        cur.execute("REFRESH MATERIALIZED VIEW track_artists")
    conn.commit()
    return n


def download_from_r2(dest: Path) -> None:
    import boto3

    client = boto3.client(
        "s3",
        endpoint_url=os.environ["R2_ENDPOINT"],
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
    )
    client.download_file(os.environ["R2_BUCKET_NAME"], R2_KEY, str(dest))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--file", type=Path, help=f"a local copy of {R2_KEY} (default: download it from R2)")
    args = parser.parse_args()
    settings = Settings()

    with tempfile.TemporaryDirectory() as tmp:
        path = args.file
        if path is None:
            from dotenv import load_dotenv

            load_dotenv(ROOT / ".env")
            path = Path(tmp) / "artist_profiles.jsonl.gz"
            print(f"Downloading {R2_KEY} from R2")
            download_from_r2(path)
        with gzip.open(path, "rt", encoding="utf-8") as lines, psycopg.connect(settings.database_url) as conn:
            artists: list[dict] = []
            n = load(conn, read_rows(lines, artists), artists)
            print(f"Upserted {n} tracks and {len(artists)} artists")


if __name__ == "__main__":
    main()
