"""Second stage: rerank each prompt's candidate tracks with each model, and judge by ear.

Per prompt (from collect.py) and model (embeddings from embed.py), the query text is
either the prompt with its parsed moods, as semantic search embeds it ('raw'), or a
caption Gemini rewrites it into ('caption'). Playlists of 30 tracks, at most 2 per
artist, all drawn from the first stage's top artists:

- baseline: what production does: artists in first-stage order, 2 random tracks each.
- <model>/<text>/fused: reciprocal rank fusion of the artist's first-stage rank and the
  track's text-audio similarity rank.
- <model>/<text>/audio: similarity alone.

Only tracks with a preview embedded by every model take part, so all methods choose
from the same pool. Gemini (JUDGE_MODEL) rates each track that is in any playlist,
once per prompt, from its preview alone (not its title or artist): 0 = does not fit,
1 = partly, 2 = fits well. A playlist scores the mean rating of its first 10 and of all
30 tracks. Ratings and captions are cached in .cache/data, so a rerun, or a new
playlist variant, only asks about tracks not rated yet.

    uv run python rerank.py                     # captions, judge, report
    uv run python rerank.py --no-judge          # playlists only, overlap with baseline
    uv run python rerank.py --judge-model gemini-3.5-flash-lite
"""

import argparse
import base64
import random
import statistics
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import httpx
import numpy as np

import common
from common import CANDIDATES, DATA, preview_path, read_json, write_json
from embed import load_vectors

from app.config import settings
from app.index_artists import generate_json

LIMIT, PER_ARTIST, RRF_K = 30, 2, 60
TOP = 10
JUDGE_BATCH = 8  # clips per request
JUDGE_MODEL = "gemini-3.5-flash"  # a stronger model than the prompt parser's: the judge decides the result
CAPTIONS = DATA / "captions.json"
JUDGMENTS = DATA / "judgments.json"
CAPTION_VERSION = "v1"
JUDGE_VERSION = "audio-v1"

CAPTION_INSTRUCTIONS = """\
Rewrite a request for a music playlist as one short description of how the music
sounds, the way a caption describes a song: genre or style, mood, tempo and energy,
instruments, vocals, production and era. Keep every musical detail the request gives
and add the typical ones it implies. Name no artists or songs. At most 30 words.
"""

JUDGE_INSTRUCTIONS = """\
You judge how well pieces of music fit a playlist request. You hear 30-second clips.
For each clip, answer with its id and a score: 2 = fits the request well, 1 = partly
fits, 0 = does not fit. Judge only from what you hear: genre, mood, energy, tempo,
instruments, vocals, era and production. Do not try to identify the artist.
"""

JUDGE_SCHEMA = {
    "type": "ARRAY",
    "items": {"type": "OBJECT", "properties": {"id": {"type": "INTEGER"}, "score": {"type": "INTEGER"}},
              "required": ["id", "score"]},
}


def raw_text(prompt: str, moods: list[str]) -> str:
    """The prompt as semantic search embeds it (app.search.prompt_embedding)."""
    return f"{prompt} (mood: {', '.join(moods)})" if moods else prompt


def captions(client: httpx.Client, prompts: list[str]) -> dict[str, str]:
    cache = read_json(CAPTIONS, {})
    key = f"{settings.gemini_model}|{CAPTION_VERSION}"
    for p in prompts:
        if f"{key}|{p}" not in cache:
            body = {
                "systemInstruction": {"parts": [{"text": CAPTION_INSTRUCTIONS}]},
                "contents": [{"role": "user", "parts": [{"text": p}]}],
                "generationConfig": {
                    "responseMimeType": "application/json", "temperature": 0,
                    "responseSchema": {"type": "OBJECT", "properties": {"caption": {"type": "STRING"}},
                                       "required": ["caption"]},
                },
            }
            cache[f"{key}|{p}"] = generate_json(client, body)["caption"].strip()
    write_json(CAPTIONS, cache)
    return {p: cache[f"{key}|{p}"] for p in prompts}


def pick(ordered: list[dict], limit: int = LIMIT) -> list[dict]:
    """The first `limit` tracks in order, at most PER_ARTIST per artist."""
    out, per = [], defaultdict(int)
    for t in ordered:
        if per[t["artist_spotify_id"]] < PER_ARTIST:
            out.append(t)
            per[t["artist_spotify_id"]] += 1
            if len(out) == limit:
                break
    return out


def baseline(prompt: str, artists: list[str], tracks: list[dict]) -> list[dict]:
    rng = random.Random(prompt)
    by_artist = defaultdict(list)
    for t in tracks:
        by_artist[t["artist_spotify_id"]].append(t)
    ordered = []
    for a in artists:
        chosen = by_artist[a][:]
        rng.shuffle(chosen)
        ordered += chosen[:PER_ARTIST]
    return ordered[:LIMIT]


def reranked(artists: list[str], tracks: list[dict], sims: np.ndarray) -> dict[str, list[dict]]:
    artist_rank = {a: i for i, a in enumerate(artists)}
    sim_rank = np.empty(len(tracks), dtype=int)
    sim_rank[np.argsort(-sims)] = np.arange(len(tracks))
    fused = [1 / (RRF_K + 1 + artist_rank[t["artist_spotify_id"]]) + 1 / (RRF_K + 1 + sim_rank[i])
             for i, t in enumerate(tracks)]
    return {
        "fused": pick([tracks[i] for i in np.argsort(-np.array(fused), kind="stable")]),
        "audio": pick([tracks[i] for i in np.argsort(-sims, kind="stable")]),
    }


def judge_body(prompt: str, ids: list[str]) -> dict:
    parts = [{"text": f"Request: {prompt}\n\nClips:"}]
    for i, sid in enumerate(ids):
        parts.append({"text": f"Clip {i}:"})
        parts.append({"inline_data": {"mime_type": "audio/mp3",
                                      "data": base64.b64encode(preview_path(sid).read_bytes()).decode()}})
    return {
        "systemInstruction": {"parts": [{"text": JUDGE_INSTRUCTIONS}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "responseSchema": JUDGE_SCHEMA,
                             "temperature": 0},
    }


def judge_all(pool: dict[str, list[dict]], model: str, workers: int) -> dict[str, dict[str, int]]:
    """Ratings of the given tracks, by prompt, asking Gemini only about unrated ones."""
    cache = read_json(JUDGMENTS, {})
    lock = threading.Lock()
    jobs = []
    for prompt, tracks in pool.items():
        ratings = cache.setdefault(f"{model}|{JUDGE_VERSION}|{prompt}", {})
        todo = [t["spotify_id"] for t in tracks if t["spotify_id"] not in ratings]
        jobs += [(prompt, ratings, todo[i:i + JUDGE_BATCH]) for i in range(0, len(todo), JUDGE_BATCH)]
    print(f"Judging {sum(len(j[2]) for j in jobs)} previews in {len(jobs)} requests")

    def run(job):
        prompt, ratings, ids = job
        with httpx.Client() as client:
            items = generate_json(client, judge_body(prompt, ids), model)
        with lock:
            for item in items:
                if 0 <= item["id"] < len(ids):
                    ratings[ids[item["id"]]] = max(0, min(2, int(item["score"])))

    done = 0
    with ThreadPoolExecutor(workers) as ex:
        for _ in ex.map(run, jobs):
            done += 1
            if done % 50 == 0:
                with lock:
                    write_json(JUDGMENTS, cache)
                print(f"{done}/{len(jobs)} requests")
    write_json(JUDGMENTS, cache)
    return {p: cache[f"{model}|{JUDGE_VERSION}|{p}"] for p in pool}


def mean(values):
    values = [v for v in values if v is not None]
    return statistics.fmean(values) if values else None


def fmt(v, digits=2):
    return "   -" if v is None else f"{v:.{digits}f}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--models", default="clap,mulan,ttmrpp")
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--judge-model", default=JUDGE_MODEL, help=f"Gemini model for the judge ({JUDGE_MODEL})")
    parser.add_argument("--workers", type=int, default=4, help="parallel judge requests")
    args = parser.parse_args()
    models = [m.strip() for m in args.models.split(",")]

    candidates = read_json(CANDIDATES)
    vectors = {m: load_vectors(DATA / f"emb_{m}.npz") for m in models}
    embedded = set.intersection(*(set(v) for v in vectors.values()))
    pool = {p: [t for t in c["tracks"] if t["spotify_id"] in embedded] for p, c in candidates.items()}
    print(f"{sum(map(len, pool.values()))} candidate tracks with every model's embedding "
          f"(of {sum(len(c['tracks']) for c in candidates.values())})")

    with httpx.Client() as client:
        caption = captions(client, list(candidates))

    from text_audio_models import MODELS

    playlists: dict[str, dict[str, list[dict]]] = defaultdict(dict)
    for p, c in candidates.items():
        playlists[p]["baseline"] = baseline(p, c["artists"], pool[p])
    for m in models:
        model = MODELS[m]()
        for p, c in candidates.items():
            if not pool[p]:
                continue
            audio = np.stack([vectors[m][t["spotify_id"]] for t in pool[p]])
            for text_kind, text in (("raw", raw_text(p, c["moods"])), ("caption", caption[p])):
                sims = audio @ model.embed_texts([text])[0]
                for how, rows in reranked(c["artists"], pool[p], sims).items():
                    playlists[p][f"{m}/{text_kind}/{how}"] = rows
        del model

    methods = list(next(iter(playlists.values())))
    in_playlists = {p: list({t["spotify_id"]: t for rows in by.values() for t in rows}.values())
                    for p, by in playlists.items()}
    ratings = {} if args.no_judge else judge_all(in_playlists, args.judge_model, args.workers)

    kinds = sorted({c["kind"] for c in candidates.values()})
    head = "  ".join(f"{k[:9]:>9}" for k in kinds)
    print(f"\n{'method':26} {'@10':>5} {'@30':>5} {'artists':>7} {'same':>5}  {head}")
    results = {}
    for method in methods:
        row = defaultdict(list)
        for p, c in candidates.items():
            rows = playlists[p][method]
            ids = [t["spotify_id"] for t in rows]
            base = {t["spotify_id"] for t in playlists[p]["baseline"]}
            r = ratings.get(p, {})
            row["@10"].append(mean(r.get(s) for s in ids[:TOP]))
            row["@30"].append(mean(r.get(s) for s in ids))
            row[c["kind"]].append(row["@30"][-1])
            row["artists"].append(len({t["artist_spotify_id"] for t in rows}))
            row["same"].append(len(set(ids) & base) / len(ids) if ids else None)
        results[method] = {k: mean(v) for k, v in row.items()}
        res = results[method]
        print(f"{method:26} {fmt(res['@10']):>5} {fmt(res['@30']):>5} {fmt(res['artists'], 1):>7} "
              f"{fmt(res['same']):>5}  " + "  ".join(f"{fmt(res.get(k)):>9}" for k in kinds))
    print("same: share of tracks also in the baseline playlist. Kind columns: mean rating @30.")

    print("\nSpeed on this machine (embed.py)")
    for m in models:
        b = read_json(DATA / f"bench_{m}.json", {})
        if b:
            audio, decode = b["audio_s"].get("median", 0), b["decode_s"].get("median", 0)
            print(f"  {m:7} {b['params_m']:>6.0f}M params, {b['dims']} dims, load {b['load_s']:.0f}s, "
                  f"audio {audio:.2f}s/preview (+{decode:.2f}s decode), "
                  f"text {b['text_ms'].get('median', 0):.0f}ms (p90 {b['text_ms'].get('p90', 0):.0f}), "
                  f"peak {b['peak_rss_gb']:.1f} GB")
    write_json(DATA / "results.json", {"results": results, "captions": caption,
                                        "playlists": {p: {m: [t["spotify_id"] for t in rows] for m, rows in by.items()}
                                                      for p, by in playlists.items()}})


if __name__ == "__main__":
    assert common.DATA.exists()
    main()
