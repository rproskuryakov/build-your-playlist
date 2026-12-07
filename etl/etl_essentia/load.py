"""Tag a few tracks per artist from their Deezer previews with Essentia models (migration 0008).

Search ranks artists, not tracks, so only `--per-artist` tracks of each artist are
analyzed, and `artist_audio` and `artist_audio_labels` average them per artist.

For each artist, most-followed first, its tracks are tried in a fixed pseudo-random
order (md5 of the Spotify id), studio versions first: remixes, live recordings, skits,
instrumentals and the like (`VARIANT_WORDS`, about 17% of the catalog) do not stand for
how the artist sounds, so they are only tried after the rest. Then: look the song up on Deezer (`deezer.py`), download the
preview, tag it (`models.py`), and write a `track_audio` row, until the artist has
`--per-artist` analyzed tracks or `--max-tries` attempts. Every attempt is written, the
misses too (status no_match, no_preview or error), so a rerun continues where the last
one stopped and never looks a track up twice; `--retry-errors` clears the 'error' rows
first. Previews are deleted once tagged: only the scores are kept.

Lookups and downloads run in `--workers` threads, tagging in the main thread. At about
1.5 s of tagging per track (M1 Pro), 8.4k artists at 4 tracks each take about 14 hours.

    uv sync --group audio      # essentia-tensorflow: Python 3.14 on macOS
    uv run python -m etl_essentia.load --limit-artists 20     # a small first run
    uv run python -m etl_essentia.load
    uv run python -m etl_essentia.load --refresh-only
"""

import argparse
import queue
import shutil
import tempfile
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

import psycopg

from etl_tracks.load import Settings

from .deezer import Deezer
from .models import MODEL_VERSION, SCORE_COLUMNS, Analysis

# Title words that mark a variant of a song, matched as whole words, case-insensitively.
VARIANT_WORDS = (
    "remix", "rmx", "mix", "live", "version", "instrumental", "skit", "intro", "interlude", "outro",
    "edit", "acapella", "a cappella", "karaoke", "demo", "ao vivo", "en vivo", "commentary",
    "sped up", "slowed",
)
VARIANT_PATTERN = r"\m(" + "|".join(VARIANT_WORDS) + r")\M"  # Postgres word boundaries

DEFAULT_MODELS_DIR = Path.home() / ".cache" / "essentia-models"
COMMIT_EVERY = 25

# Untried tracks of the artists that still need analyzed tracks: up to max_tries attempts
# per artist in all, counting earlier runs. Rows come grouped by artist.
CANDIDATES_SQL = """
WITH done AS (
    SELECT artist_spotify_id,
           count(*) FILTER (WHERE status = 'ok') AS ok,
           count(*) AS tried
    FROM track_audio
    GROUP BY artist_spotify_id
),
todo AS (
    SELECT a.spotify_id AS artist_spotify_id, a.followers,
           coalesce(d.ok, 0) AS ok, coalesce(d.tried, 0) AS tried
    FROM artists a
    LEFT JOIN done d ON d.artist_spotify_id = a.spotify_id
    WHERE coalesce(d.ok, 0) < %(per_artist)s AND coalesce(d.tried, 0) < %(max_tries)s
    ORDER BY a.followers DESC NULLS LAST, a.spotify_id
    LIMIT %(limit_artists)s
),
candidates AS (
    SELECT t.spotify_id, t.artist_spotify_id, t.artist, t.title, todo.ok, todo.tried, todo.followers,
           row_number() OVER (
               PARTITION BY t.artist_spotify_id ORDER BY t.title ~* %(variant_pattern)s, md5(t.spotify_id)
           ) AS n
    FROM tracks t
    JOIN todo USING (artist_spotify_id)
    WHERE NOT EXISTS (SELECT 1 FROM track_audio x WHERE x.spotify_id = t.spotify_id)
)
SELECT spotify_id, artist_spotify_id, artist, title, ok
FROM candidates
WHERE n <= %(max_tries)s - tried
ORDER BY followers DESC NULLS LAST, artist_spotify_id, n
"""

ROW_COLUMNS = ("spotify_id", "artist_spotify_id", "status", "deezer_id", "model_version", *SCORE_COLUMNS, "embedding")

INSERT_SQL = f"""
INSERT INTO track_audio ({", ".join(ROW_COLUMNS)})
VALUES ({", ".join(f"%({c})s::vector" if c == "embedding" else f"%({c})s" for c in ROW_COLUMNS)})
ON CONFLICT (spotify_id) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in ROW_COLUMNS if c != "spotify_id")},
    analyzed_at = now()
"""

LABELS_SQL = """
INSERT INTO track_audio_labels (spotify_id, source, label, score)
VALUES (%s, %s, %s, %s)
ON CONFLICT (spotify_id, source, label) DO UPDATE SET score = EXCLUDED.score
"""


@dataclass
class Track:
    spotify_id: str
    artist_spotify_id: str
    artist: str
    title: str


@dataclass
class Fetched:
    """A track's lookup: the preview on disk when status is 'ok', else why not."""

    track: Track
    status: str  # ok, no_match, no_preview, error
    deezer_id: int | None = None
    path: Path | None = None
    error: str = ""


@dataclass
class ArtistJob:
    tracks: list[Track]
    need: int  # analyzed tracks still wanted


def artist_jobs(rows: Iterable[tuple], per_artist: int) -> list[ArtistJob]:
    """Group CANDIDATES_SQL rows into one job per artist, keeping their order."""
    jobs = []
    for _, group in groupby(rows, key=lambda r: r[1]):
        group = list(group)
        jobs.append(ArtistJob(tracks=[Track(*r[:4]) for r in group], need=per_artist - group[0][4]))
    return jobs


def fetch_track(deezer: Deezer, track: Track, tmp: Path) -> Fetched:
    try:
        match = deezer.find(track.artist, track.title)
        if match is None:
            return Fetched(track, "no_match")
        if not match.preview_url:
            return Fetched(track, "no_preview", match.deezer_id)
        path = tmp / f"{track.spotify_id}.mp3"
        deezer.download(match.preview_url, path)
        return Fetched(track, "ok", match.deezer_id, path)
    except Exception as exc:  # noqa: BLE001 -- DeezerError, or anything else: a dead worker thread would go unnoticed
        return Fetched(track, "error", error=str(exc) or type(exc).__name__)


def fetch_artist(deezer: Deezer, job: ArtistJob, tmp: Path, out: queue.Queue) -> None:
    """Try the artist's tracks in order until `need` previews are downloaded."""
    got = 0
    for track in job.tracks:
        if got >= job.need:
            return
        fetched = fetch_track(deezer, track, tmp)
        out.put(fetched)  # blocks while the tagger is behind, which bounds the files on disk
        got += fetched.status == "ok"


def row(fetched: Fetched, analysis: Analysis | None) -> dict:
    """A track_audio row; scores and the embedding only for an analyzed track."""
    t = fetched.track
    r = {"spotify_id": t.spotify_id, "artist_spotify_id": t.artist_spotify_id, "status": fetched.status,
         "deezer_id": fetched.deezer_id, "model_version": None, "embedding": None}
    r.update(dict.fromkeys(SCORE_COLUMNS))
    if analysis is not None:
        r.update(analysis.scores, model_version=MODEL_VERSION)
        if analysis.embedding is not None:
            r["embedding"] = "[" + ",".join(f"{x:.6g}" for x in analysis.embedding) + "]"
    return r


def write(cur, fetched: Fetched, analysis: Analysis | None) -> None:
    cur.execute(INSERT_SQL, row(fetched, analysis))
    if analysis is not None:
        cur.executemany(LABELS_SQL, [(fetched.track.spotify_id, *label) for label in analysis.labels])


def refresh(conn) -> None:
    conn.rollback()  # after an interrupted run, drop its uncommitted rows first
    with conn.cursor() as cur:
        cur.execute("REFRESH MATERIALIZED VIEW artist_audio")
        cur.execute("REFRESH MATERIALIZED VIEW artist_audio_labels")
    conn.commit()


def run(conn, jobs: list[ArtistJob], tagger, deezer: Deezer, workers: int) -> dict[str, int]:
    """Fetch previews in worker threads and tag them here, writing each attempt."""
    tmp = Path(tempfile.mkdtemp(prefix="etl_essentia-"))
    out: queue.Queue = queue.Queue(maxsize=workers * 2)
    todo: queue.Queue = queue.Queue()
    for job in jobs:
        todo.put(job)
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            try:
                job = todo.get_nowait()
            except queue.Empty:
                return
            fetch_artist(deezer, job, tmp, out)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
    for t in threads:
        t.start()

    counts: dict[str, int] = {}
    started, written = time.monotonic(), 0
    try:
        with conn.cursor() as cur:
            while any(t.is_alive() for t in threads) or not out.empty():
                try:
                    fetched = out.get(timeout=1)
                except queue.Empty:
                    continue
                analysis = None
                if fetched.status == "ok":
                    try:
                        analysis = tagger.analyze(fetched.path)
                    except Exception as exc:  # noqa: BLE001 -- a preview Essentia cannot decode, or too short
                        fetched.status, fetched.error = "error", f"analyze: {exc}"
                    finally:
                        fetched.path.unlink(missing_ok=True)
                if fetched.error:
                    print(f"{fetched.track.artist} - {fetched.track.title}: {fetched.error}")
                write(cur, fetched, analysis)
                counts[fetched.status] = counts.get(fetched.status, 0) + 1
                written += 1
                if written % COMMIT_EVERY == 0:
                    conn.commit()
                    rate = written / (time.monotonic() - started)
                    print(f"{written} tracks ({rate:.2f}/s): {counts}")
        conn.commit()
    finally:
        stop.set()
        shutil.rmtree(tmp, ignore_errors=True)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--per-artist", type=int, default=4, help="analyzed tracks wanted per artist")
    parser.add_argument("--max-tries", type=int, default=12, help="tracks looked up per artist at most, in all runs")
    parser.add_argument("--limit-artists", type=int, help="only this many artists, most-followed first")
    parser.add_argument("--workers", type=int, default=16, help="threads looking up and downloading previews")
    parser.add_argument("--requests-per-second", type=float, default=9.0, help="Deezer API pace (its limit is 10)")
    parser.add_argument("--models-dir", type=Path, default=DEFAULT_MODELS_DIR)
    parser.add_argument("--retry-errors", action="store_true", help="try the tracks that failed with an error again")
    parser.add_argument("--refresh-only", action="store_true", help="refresh the artist views and stop")
    args = parser.parse_args()

    with psycopg.connect(Settings().database_url) as conn:
        if args.refresh_only:
            refresh(conn)
            return
        if args.retry_errors:
            conn.execute("DELETE FROM track_audio WHERE status = 'error'")
            conn.commit()
        params = {"per_artist": args.per_artist, "max_tries": args.max_tries, "limit_artists": args.limit_artists,
                  "variant_pattern": VARIANT_PATTERN}
        jobs = artist_jobs(conn.execute(CANDIDATES_SQL, params), args.per_artist)
        print(f"{len(jobs)} artists need tracks analyzed")
        if not jobs:
            return

        from .models import Tagger

        tagger = Tagger(args.models_dir)
        try:
            counts = run(conn, jobs, tagger, Deezer(args.requests_per_second), args.workers)
            print(f"Done: {counts}")
        finally:
            refresh(conn)


if __name__ == "__main__":
    main()
