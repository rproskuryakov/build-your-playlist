"""Copy genres from MongoDB (scraper output) into the Postgres `genres` table."""

from collections.abc import Iterable, Iterator

import psycopg
from pydantic_settings import BaseSettings, SettingsConfigDict
from pymongo import MongoClient

# Must match the columns in db/migrations/0001_genres.sql (minus id, scraped_at handled below).
COLUMNS = (
    "name",
    "spotify_id",
    "example_artist",
    "example_track",
    "preview_url",
    "x",
    "y",
    "font_size_pct",
    "color",
    "scraped_at",
)

UPSERT_SQL = f"""
INSERT INTO genres ({", ".join(COLUMNS)})
VALUES ({", ".join(f"%({c})s" for c in COLUMNS)})
ON CONFLICT (name) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS if c != "name")}
"""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")

    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db: str = "scraper"
    database_url: str = "postgresql://postgres:postgres@localhost:5432/playlist"


def to_row(doc: dict) -> dict:
    """Map a Mongo genre document to a Postgres row; missing fields become NULL."""
    return {c: doc.get(c) for c in COLUMNS}


def read_rows(collection) -> Iterator[dict]:
    for doc in collection.find({"name": {"$type": "string"}}):
        yield to_row(doc)


def load(conn, rows: Iterable[dict]) -> int:
    n = 0
    with conn.cursor() as cur:
        for row in rows:
            cur.execute(UPSERT_SQL, row)
            n += 1
    conn.commit()
    return n


def main() -> None:
    s = Settings()
    genres = MongoClient(s.mongo_uri)[s.mongo_db]["genres"]
    with psycopg.connect(s.database_url) as conn:
        print(f"Upserted {load(conn, read_rows(genres))} genres")


if __name__ == "__main__":
    main()
