"""Parse every artist profile stored in R2 into one gzipped JSON-lines file in R2.

Each line is one artist: `parse_artist_profile` output (spotify_id, name, followers,
genres, releases with their tracks, fans_also_like) plus `snapshot`, the Wayback
capture timestamp. Profiles whose captures list no releases are kept with
`releases: []`; pages the parser cannot read at all are skipped and counted.
The file is rebuilt from scratch on each run.

    uv run python -m everynoise.export_profiles
"""

import gzip
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv
from scrapy.http import HtmlResponse

from everynoise.parsing import parse_artist_profile
from everynoise.r2 import R2Store

PROFILES = "everynoise/wayback/artist_profiles/"
OUTPUT_KEY = "everynoise/parsed/artist_profiles.jsonl.gz"


def profile_record(body: bytes, metadata: dict[str, str]) -> dict | None:
    profile = parse_artist_profile(HtmlResponse("https://everynoise.com/", body=body, encoding="utf-8"))
    if profile is None:
        return None
    return {**profile, "snapshot": metadata.get("snapshot")}


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    store = R2Store.from_env()
    keys = sorted(store.keys(PROFILES))
    written = skipped = releases = tracks = 0
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "artist_profiles.jsonl.gz"
        with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as out, ThreadPoolExecutor(16) as pool:
            for key, record in zip(keys, pool.map(lambda k: profile_record(*store.get(k)), keys), strict=True):
                if record is None:
                    skipped += 1
                    print("skipped, no artist on the page:", key)
                    continue
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                written += 1
                releases += len(record["releases"])
                tracks += sum(len(r["tracks"]) for r in record["releases"])
                if written % 1000 == 0:
                    print(f"  {written} parsed")
        size = path.stat().st_size
        store.put_gzipped_file(OUTPUT_KEY, path, "application/x-ndjson")
    print(
        f"{written} artists ({skipped} skipped), {releases} releases, {tracks} track rows; "
        f"{size / 1e6:.1f} MB gzipped at {OUTPUT_KEY}"
    )


if __name__ == "__main__":
    main()
