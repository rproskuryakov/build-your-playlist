"""Load tracks from the parsed everynoise artist profiles into the Postgres `tracks` table.

The input is `everynoise/parsed/artist_profiles.jsonl.gz` (written by
`scraper/everynoise/export_profiles.py`): one artist per line with genres and releases.
Each track is credited to the profile's artist and tagged with that artist's genres.

- `appears_on` releases are skipped: their tracks belong to another artist, and the
  profile does not say which one per track.
- Within one artist, a song released more than once (single, then album, then
  compilation) is kept once, from its earliest release.
- A track id seen under several artists keeps the first artist read.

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


def artist_tracks(profile: dict) -> Iterator[dict]:
    """The profile artist's own tracks, one per song, earliest release first."""
    releases = sorted(
        (r for r in profile.get("releases", []) if r.get("type") in RELEASE_ORDER),
        key=lambda r: (r.get("release_date") or "9999", RELEASE_ORDER[r["type"]]),
    )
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


def read_rows(lines: Iterable[str]) -> Iterator[dict]:
    seen: set[str] = set()
    for line in lines:
        profile = json.loads(line)
        if not profile.get("name"):
            continue
        for row in artist_tracks(profile):
            if row["spotify_id"] not in seen:
                seen.add(row["spotify_id"])
                yield row


def load(conn, rows: Iterable[dict]) -> int:
    n = 0
    with conn.cursor() as cur:
        cur.execute(STAGE_SQL)
        with cur.copy(f"COPY tracks_stage ({', '.join(COLUMNS)}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row([row[c] for c in COLUMNS])
                n += 1
        cur.execute(UPSERT_SQL)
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
            print(f"Upserted {load(conn, read_rows(lines))} tracks")


if __name__ == "__main__":
    main()
