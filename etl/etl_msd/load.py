"""Load Million Song Dataset facts for the catalog tracks it knows (migration 0009).

Catalog tracks are matched to MSD tracks by artist and title (`keys.song_key`). Then:

- `track_features`: tempo, key, mode, loudness, time signature, duration and year, from
  the MSD summary file (`msd_summary_file.h5`).
- `track_tags`: the Last.fm tags of each matched track (`lastfm_train.zip`, `lastfm_test.zip`).
- `artist_links` ('lastfm'): Last.fm's similar tracks, rolled up to catalog artists.
- `artist_links` ('echonest'): MSD's similar artists, when `artist_similarity.db` is in
  --data-dir or R2. MSD's copy cannot be downloaded: its host (ee.columbia.edu/~thierry)
  answers 403.

Each run replaces everything these tables hold, then refreshes `artist_tags` and
`tag_names`. A file missing from --data-dir is downloaded from R2 (`msd/<name>`, R2_* in
the repo-root .env), or else from millionsongdataset.com and then uploaded to R2: the
MSD server is slow (a few hundred KB a second for about 1.6 GB) and may not last.

    uv run python -m etl_msd.load --data-dir ~/msd
"""

import argparse
import json
import os
import sqlite3
import urllib.request
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from pathlib import Path

import psycopg

from etl_tracks.load import ROOT, Settings

from .keys import song_key

BASE_URL = "http://millionsongdataset.com/sites/default/files"  # HTTPS is refused
FILES = {
    "msd_summary_file.h5": f"{BASE_URL}/AdditionalFiles/msd_summary_file.h5",
    "lastfm_train.zip": f"{BASE_URL}/lastfm/lastfm_train.zip",
    "lastfm_test.zip": f"{BASE_URL}/lastfm/lastfm_test.zip",
}
LASTFM_FILES = ("lastfm_train.zip", "lastfm_test.zip")
SIMILARITY_FILE = "artist_similarity.db"  # optional: R2 only, see above
R2_PREFIX = "msd/"

MIN_TAG_WEIGHT = 10  # Last.fm's long tail of tags below this is mostly noise
MAX_TAG_LENGTH = 40

FEATURE_COLUMNS = (
    "spotify_id", "artist_spotify_id", "msd_track_id", "tempo", "key", "key_confidence", "mode", "mode_confidence",
    "loudness", "time_signature", "duration", "year",
)
TAG_COLUMNS = ("spotify_id", "tag", "weight")
LINK_COLUMNS = ("spotify_id", "similar_spotify_id", "source", "weight")


Hit = tuple[str, str | None]  # a catalog track: (spotify_id, artist_spotify_id)


def catalog_keys(rows: Iterable[tuple[str, str, str, str | None]]) -> dict[tuple[str, str], list[Hit]]:
    """(artist, title) key -> every catalog track with that key.

    One song often has several catalog tracks ("Help!", "Help! - Remastered 2009"), and
    an MSD track applies to all of them.
    """
    keys: dict[tuple[str, str], list[Hit]] = defaultdict(list)
    for spotify_id, artist, title, artist_id in rows:
        keys[song_key(artist, title)].append((spotify_id, artist_id))
    return dict(keys)


def _text(value) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def read_summary(path: Path) -> Iterator[dict]:
    """One dict per MSD track, from the summary file's three aligned tables."""
    import h5py

    with h5py.File(path, "r") as f:
        analysis, metadata, musicbrainz = f["analysis/songs"], f["metadata/songs"], f["musicbrainz/songs"]
        chunk = 100_000
        for start in range(0, len(analysis), chunk):
            a = analysis[start:start + chunk]
            m = metadata[start:start + chunk]
            b = musicbrainz[start:start + chunk]
            for i in range(len(a)):
                yield {
                    "msd_track_id": _text(a["track_id"][i]),
                    "msd_artist_id": _text(m["artist_id"][i]),
                    "artist": _text(m["artist_name"][i]),
                    "title": _text(m["title"][i]),
                    "tempo": float(a["tempo"][i]),
                    "key": int(a["key"][i]),
                    "key_confidence": float(a["key_confidence"][i]),
                    "mode": int(a["mode"][i]),
                    "mode_confidence": float(a["mode_confidence"][i]),
                    "loudness": float(a["loudness"][i]),
                    "time_signature": int(a["time_signature"][i]),
                    "duration": float(a["duration"][i]),
                    "year": int(b["year"][i]),
                }


def feature_row(spotify_id: str, artist_id: str | None, song: dict) -> dict:
    """A track_features row; MSD writes 0 for an unknown tempo, time signature or year."""
    return {
        "spotify_id": spotify_id,
        "artist_spotify_id": artist_id,
        "msd_track_id": song["msd_track_id"],
        "tempo": song["tempo"] or None,
        "key": song["key"],
        "key_confidence": song["key_confidence"],
        "mode": song["mode"],
        "mode_confidence": song["mode_confidence"],
        "loudness": song["loudness"],
        "time_signature": song["time_signature"] or None,
        "duration": song["duration"],
        "year": song["year"] or None,
    }


class Matches:
    """MSD tracks matched to catalog tracks, and MSD artists to catalog artists."""

    def __init__(self, keys: dict[tuple[str, str], list[Hit]]):
        self.keys = keys
        self.track: dict[str, list[str]] = {}  # MSD track id -> spotify_ids
        self.artist_of: dict[str, str] = {}  # spotify_id -> artist spotify id
        self._artist_votes: dict[str, Counter] = defaultdict(Counter)  # MSD artist id -> catalog artists

    def features(self, songs: Iterable[dict]) -> Iterator[dict]:
        """Feature rows of the songs that match catalog tracks, one per catalog track.

        When several MSD tracks match one catalog track, the first gives its features; the
        tags of all of them count.
        """
        for song in songs:
            hits = self.keys.get(song_key(song["artist"], song["title"]))
            if not hits:
                continue
            self.track[song["msd_track_id"]] = [spotify_id for spotify_id, _ in hits]
            for spotify_id, artist_id in hits:
                if artist_id:
                    self._artist_votes[song["msd_artist_id"]][artist_id] += 1
                if spotify_id in self.artist_of:
                    continue
                self.artist_of[spotify_id] = artist_id or ""
                yield feature_row(spotify_id, artist_id, song)

    def artist(self, msd_artist_id: str) -> str | None:
        """The catalog artist most of an MSD artist's matched tracks belong to."""
        votes = self._artist_votes.get(msd_artist_id)
        return votes.most_common(1)[0][0] if votes else None


def read_lastfm(paths: Iterable[Path]) -> Iterator[dict]:
    """The per-track JSON documents in the Last.fm archives."""
    for path in paths:
        with zipfile.ZipFile(path) as archive:
            for name in archive.namelist():
                if name.endswith(".json"):
                    yield json.loads(archive.read(name))


def tag_rows(spotify_id: str, tags: list) -> Iterator[dict]:
    """Track tags at or above MIN_TAG_WEIGHT, lowercased, one row per tag."""
    seen: set[str] = set()
    for tag, weight in tags:
        tag, weight = tag.strip().lower(), int(weight)
        if weight < MIN_TAG_WEIGHT or not tag or len(tag) > MAX_TAG_LENGTH or tag in seen:
            continue
        seen.add(tag)
        yield {"spotify_id": spotify_id, "tag": tag, "weight": weight}


def lastfm_rows(docs: Iterable[dict], matches: Matches) -> tuple[list[dict], list[dict]]:
    """Tag rows of matched tracks, and 'lastfm' artist links from their similar tracks."""
    tags: dict[str, dict] = {}
    links: Counter = Counter()
    for doc in docs:
        spotify_ids = matches.track.get(doc.get("track_id"), [])
        for spotify_id in spotify_ids:
            for row in tag_rows(spotify_id, doc.get("tags") or []):
                tags.setdefault((spotify_id, row["tag"]), row)
        artists = {matches.artist_of.get(s) for s in spotify_ids} - {None, ""}
        for similar_id, score in doc.get("similars") or []:
            others = {matches.artist_of.get(s) for s in matches.track.get(similar_id, [])} - {None, ""}
            for artist in artists:
                for other in others - {artist}:
                    links[artist, other] += float(score)
    link_rows = [
        {"spotify_id": a, "similar_spotify_id": b, "source": "lastfm", "weight": w} for (a, b), w in links.items()
    ]
    return list(tags.values()), link_rows


def echonest_links(path: Path, matches: Matches) -> list[dict]:
    """MSD's similar-artist pairs whose two artists both match catalog artists."""
    links: set[tuple[str, str]] = set()
    with sqlite3.connect(path) as db:
        for target, similar in db.execute("SELECT target, similar FROM similarity"):
            a, b = matches.artist(target), matches.artist(similar)
            if a and b and a != b:
                links.add((a, b))
    return [{"spotify_id": a, "similar_spotify_id": b, "source": "echonest", "weight": 1.0} for a, b in links]


def _copy(cur, table: str, columns: tuple[str, ...], rows: Iterable[dict]) -> int:
    n = 0
    with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row([row[c] for c in columns])
            n += 1
    return n


def load(conn, features: list[dict], tags: list[dict], links: list[dict]) -> None:
    """Replace the MSD tables with these rows, then refresh the views built on them."""
    with conn.cursor() as cur:
        cur.execute("TRUNCATE track_features, track_tags, artist_links")
        _copy(cur, "track_features", FEATURE_COLUMNS, features)
        _copy(cur, "track_tags", TAG_COLUMNS, tags)
        _copy(cur, "artist_links", LINK_COLUMNS, links)
        cur.execute("REFRESH MATERIALIZED VIEW artist_tags")
        cur.execute("REFRESH MATERIALIZED VIEW tag_names")
    conn.commit()


def r2_client():
    import boto3
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    return boto3.client(
        "s3",
        endpoint_url=os.environ["R2_ENDPOINT"],
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
    )


def in_r2(client, bucket: str, key: str) -> bool:
    from botocore.exceptions import ClientError

    try:
        client.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def fetch(data_dir: Path, names: Iterable[str], client=None) -> None:
    """Put each named file in data_dir: from R2, or else from the MSD site, then into R2.

    Downloads go through a .part file, so a broken one is not mistaken for a whole one.
    A name without an MSD URL (SIMILARITY_FILE) is only fetched when R2 has it.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    client = client or r2_client()
    bucket = os.environ["R2_BUCKET_NAME"]
    for name in names:
        dest, key = data_dir / name, R2_PREFIX + name
        if dest.exists():
            continue
        part = dest.with_suffix(dest.suffix + ".part")
        if in_r2(client, bucket, key):
            print(f"Downloading {key} from R2")
            client.download_file(bucket, key, str(part))
        elif name in FILES:
            print(f"Downloading {FILES[name]}")
            urllib.request.urlretrieve(FILES[name], part)
            print(f"Uploading {key} to R2")
            client.upload_file(str(part), bucket, key)
        else:
            continue
        part.rename(dest)


def upload(data_dir: Path, client=None) -> None:
    """Copy the MSD files already in data_dir to R2, skipping those R2 has."""
    client = client or r2_client()
    bucket = os.environ["R2_BUCKET_NAME"]
    for name in [*FILES, SIMILARITY_FILE]:
        path, key = data_dir / name, R2_PREFIX + name
        if path.exists() and not in_r2(client, bucket, key):
            print(f"Uploading {key} to R2")
            client.upload_file(str(path), bucket, key)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-dir", type=Path, required=True, help="where the MSD files are, or are downloaded to")
    parser.add_argument("--upload-only", action="store_true", help="copy the files in --data-dir to R2 and stop")
    args = parser.parse_args()
    if args.upload_only:
        upload(args.data_dir)
        return
    fetch(args.data_dir, [*FILES, SIMILARITY_FILE])

    with psycopg.connect(Settings().database_url) as conn:
        keys = catalog_keys(conn.execute("SELECT spotify_id, artist, title, artist_spotify_id FROM tracks"))
        matches = Matches(keys)
        features = list(matches.features(read_summary(args.data_dir / "msd_summary_file.h5")))
        n_tracks = sum(len(hits) for hits in keys.values())
        print(f"Matched {len(features)} of {n_tracks} catalog tracks to MSD")
        tags, links = lastfm_rows(read_lastfm(args.data_dir / n for n in LASTFM_FILES), matches)
        print(f"{len(tags)} Last.fm tags, {len(links)} Last.fm artist links")
        similarity = args.data_dir / SIMILARITY_FILE
        if similarity.exists():
            echonest = echonest_links(similarity, matches)
            print(f"{len(echonest)} Echo Nest artist links")
            links += echonest
        load(conn, features, tags, links)


if __name__ == "__main__":
    main()
