"""Rank artists by how many genre pages list them, so the most connected download first.

Reads the genre pages stored in R2 by `wayback_download` and writes the ranking to
R2 as gzipped JSON lines `{"name": <artist id>, "genre_pages": n, "best_rank": r}`,
most genre pages first. `wayback_download -a order=priority` downloads in that order.

    uv run python -m everynoise.priority
"""

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv
from scrapy.http import HtmlResponse

from everynoise.parsing import parse_genre_page
from everynoise.r2 import R2Store

GENRE_PAGES = "everynoise/wayback/genre_pages/"
PRIORITY_KEY = "everynoise/wayback/index/artists/priority.jsonl.gz"


def artists_on_page(body: bytes) -> dict[str, int]:
    """Artist id -> its best (lowest) rank on one genre page."""
    out: dict[str, int] = {}
    for t in parse_genre_page(HtmlResponse("https://everynoise.com/", body=body, encoding="utf-8")):
        aid = t["artist_spotify_id"]
        if aid:
            out[aid] = min(out.get(aid, t["rank"]), t["rank"])
    return out


def rank(pages: list[dict[str, int]]) -> list[dict]:
    counts: Counter[str] = Counter()
    best: dict[str, int] = {}
    for page in pages:
        for aid, r in page.items():
            counts[aid] += 1
            best[aid] = min(best.get(aid, r), r)
    rows = [{"name": aid, "genre_pages": n, "best_rank": best[aid]} for aid, n in counts.items()]
    rows.sort(key=lambda row: (-row["genre_pages"], row["best_rank"], row["name"]))
    return rows


def load_priority(store: R2Store) -> list[str]:
    """Artist ids in download order, or [] if no ranking is stored."""
    try:
        text = store.get_bytes(PRIORITY_KEY).decode()
    except store.s3.exceptions.NoSuchKey:
        return []
    return [json.loads(line)["name"] for line in text.splitlines() if line]


def main() -> None:
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    store = R2Store.from_env()
    keys = sorted(store.keys(GENRE_PAGES))
    with ThreadPoolExecutor(16) as pool:
        pages = list(pool.map(lambda k: artists_on_page(store.get_bytes(k)), keys))
    rows = rank(pages)
    body = "".join(json.dumps(r) + "\n" for r in rows).encode()
    store.put_bytes(PRIORITY_KEY, body, "application/x-ndjson")
    print(f"{len(keys)} genre pages, {len(rows)} artists ranked, saved to {PRIORITY_KEY}")
    for row in rows[:5]:
        print(" ", row)


if __name__ == "__main__":
    main()
