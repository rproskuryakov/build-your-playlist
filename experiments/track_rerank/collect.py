"""Stage one and the audio: candidate artists and tracks per eval prompt, with their previews.

For each prompt in backend/eval/prompts.toml, the production first stage (semantic
search on, the eval's cached criteria and seed) ranks the top `--artists` artists. Each
artist gets up to `--per-artist` candidate tracks: tracks the Essentia loader already
found on Deezer first, then studio versions before remixes and live recordings (as in
etl_essentia). Their 30-second Deezer previews are downloaded to .cache/data/previews.

A track whose Deezer id is known (track_audio) costs one /track/{id} request for a fresh
preview link; any other is searched as etl_essentia does. Do not run this beside the
Essentia loader: both pace themselves to Deezer's 50-requests-per-5-seconds limit alone.

    uv run python collect.py               # stage one, then previews; resumes
    uv run python collect.py --stage-one   # only write candidates.json
"""

import argparse
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import common
from common import CANDIDATES, PREVIEW_INDEX, preview_path, read_json, write_json

from app import search
from app.config import settings
from app.embeddings import get_embedder
from app.evaluate import SEED, cached_criteria, load_prompts
from app.matching import match_artists, match_genres
from app.search import prompt_embedding, search_by_artists
from etl_essentia.deezer import Deezer, DeezerError, Match
from etl_essentia.load import VARIANT_PATTERN
from pgvector.psycopg import register_vector
from psycopg import connect
from psycopg.rows import dict_row

TRACKS_SQL = """
SELECT spotify_id, title, artist, artist_spotify_id, genres, deezer_id FROM (
    SELECT t.spotify_id, t.title, t.artist, t.artist_spotify_id, t.genres,
           CASE WHEN a.status = 'ok' THEN a.deezer_id END AS deezer_id,
           row_number() OVER (
               PARTITION BY t.artist_spotify_id
               ORDER BY (a.status = 'ok') IS TRUE DESC, t.title ~* %(variant)s, md5(t.spotify_id)
           ) AS n
    FROM tracks t
    LEFT JOIN track_audio a USING (spotify_id)
    WHERE t.artist_spotify_id = ANY(%(ids)s)
) x
WHERE n <= %(per_artist)s
ORDER BY artist_spotify_id, n
"""


def ranked_artists(conn, text: str, criteria, embedder, limit: int) -> list[str]:
    """The first stage's top artists, best first: production search with one track each."""
    genres, artists = [], []
    if criteria is not None:
        genres, artists = match_genres(conn, criteria.genres), match_artists(conn, criteria.artists)
    embedding = prompt_embedding(embedder, text, criteria)
    tempo = criteria.tempo if criteria is not None else None
    conn.execute("SELECT setseed(%s)", (SEED,))
    search.PER_ARTIST = 1
    rows = search_by_artists(conn, genres, artists, limit, embedding, tempo=tempo)
    ids = [r["spotify_id"] for r in rows]
    rows = conn.execute("SELECT spotify_id, artist_spotify_id FROM tracks WHERE spotify_id = ANY(%s)", (ids,))
    artist_of = {r["spotify_id"]: r["artist_spotify_id"] for r in rows}
    return list(dict.fromkeys(artist_of[i] for i in ids if artist_of.get(i)))


def stage_one(n_artists: int, per_artist: int) -> dict:
    prompts = load_prompts()
    criteria = cached_criteria(prompts, refresh=False)
    embedder = get_embedder()
    out = {}
    with connect(settings.database_url, row_factory=dict_row) as conn:
        register_vector(conn)
        for p in prompts:
            artist_ids = ranked_artists(conn, p.text, criteria[p.text], embedder, n_artists)
            tracks = conn.execute(TRACKS_SQL, {"ids": artist_ids, "per_artist": per_artist,
                                               "variant": VARIANT_PATTERN}).fetchall()
            c = criteria[p.text]
            out[p.text] = {
                "kind": p.kind,
                "moods": c.moods if c else [],
                "artists": artist_ids,
                "tracks": [dict(t) for t in tracks],
            }
            print(f"{p.text[:50]:50} {len(artist_ids)} artists, {len(tracks)} tracks")
    write_json(CANDIDATES, out)
    return out


def fresh_preview(deezer: Deezer, deezer_id: int) -> str:
    """A new preview link for a known Deezer track (links expire minutes after issue)."""
    url = f"https://api.deezer.com/track/{deezer_id}"
    for attempt in range(5):
        deezer.pacer.wait()
        body = json.loads(deezer._get(url))
        error = body.get("error")
        if not error:
            return body.get("preview") or ""
        if error.get("code") != 4:  # anything but the quota error is final
            return ""
        deezer.pacer.pause(5 * (attempt + 1))
    raise DeezerError("track: retries exhausted")


def fetch(deezer: Deezer, track: dict) -> dict:
    path = preview_path(track["spotify_id"])
    try:
        match = None
        if track["deezer_id"]:
            match = Match(track["deezer_id"], fresh_preview(deezer, track["deezer_id"]))
        if match is None or not match.preview_url:
            match = deezer.find(track["artist"], track["title"]) or match
        if match is None:
            return {"status": "no_match"}
        if not match.preview_url:
            return {"status": "no_preview", "deezer_id": match.deezer_id}
        for attempt in range(6):  # the audio CDN answers bursts with 429
            try:
                deezer.download(match.preview_url, path)
                break
            except DeezerError as exc:
                if "429" not in str(exc) or attempt == 5:
                    raise
                time.sleep(10 * (attempt + 1))
        return {"status": "ok", "deezer_id": match.deezer_id}
    except Exception as exc:  # noqa: BLE001 -- recorded and retried on the next run
        return {"status": "error", "error": str(exc) or type(exc).__name__}


def download(candidates: dict, workers: int) -> None:
    index = read_json(PREVIEW_INDEX, {})
    tracks = {t["spotify_id"]: t for c in candidates.values() for t in c["tracks"]}
    todo = [t for sid, t in tracks.items()
            if index.get(sid, {}).get("status") in (None, "error")
            or (index[sid]["status"] == "ok" and not preview_path(sid).exists())]
    print(f"{len(tracks)} candidate tracks, {len(todo)} previews to fetch")
    deezer, lock, done = Deezer(), threading.Lock(), 0
    with ThreadPoolExecutor(workers) as pool:
        for track, result in zip(todo, pool.map(lambda t: fetch(deezer, t), todo)):
            with lock:
                index[track["spotify_id"]] = result
                done += 1
                if done % 200 == 0 or done == len(todo):
                    write_json(PREVIEW_INDEX, index)
                    statuses = {}
                    for r in index.values():
                        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
                    print(f"{done}/{len(todo)}: {statuses}")
    write_json(PREVIEW_INDEX, index)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--artists", type=int, default=30, help="first-stage artists per prompt")
    parser.add_argument("--per-artist", type=int, default=8, help="candidate tracks per artist")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--stage-one", action="store_true", help="only rank artists and pick candidate tracks")
    args = parser.parse_args()
    candidates = stage_one(args.artists, args.per_artist)
    if not args.stage_one:
        download(candidates, args.workers)


if __name__ == "__main__":
    assert common.DATA.exists()
    main()
