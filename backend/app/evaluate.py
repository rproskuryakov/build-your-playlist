"""Score playlist search on the prompts in eval/prompts.toml: `uv run python -m app.evaluate`.

Each prompt runs through `playlist_tracks` with semantic search off and on, and each
playlist is scored:

- genre fit: share of tracks whose artist has one of the prompt's `genres`
- artist recall: share of the prompt's `artists` that appear
- avoided: share of tracks with one of the prompt's `avoid_genres` (lower is better)
- artists: distinct artists in the playlist
- judge: Gemini's rating of each artist's fit, 0 (no) to 2 (yes), averaged over tracks.
  The judge sees the artist's name, genres and track titles, not the description that
  semantic search ranks by, so it does not grade that text against itself.

Runs are repeatable: parsed prompts are cached in eval/criteria_cache.json and judge
ratings in eval/judgments.json (both committed; delete an entry, or pass
--refresh-criteria, to ask Gemini again), and the database's random tie-breaks are
seeded. A rerun after a search change therefore measures the search, not Gemini.

    uv run python -m app.evaluate                  # both modes, with the judge
    uv run python -m app.evaluate --check          # names in prompts.toml missing from the catalog
    uv run python -m app.evaluate --no-judge --out run.json
"""

import argparse
import json
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import tomllib
from pgvector.psycopg import register_vector
from psycopg import connect
from psycopg.rows import dict_row

from .config import settings
from .embeddings import get_embedder
from .index_artists import generate_json
from .prompt_parser import PromptCriteria, parse_prompt
from .search import playlist_tracks

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
PROMPTS = EVAL_DIR / "prompts.toml"
CRITERIA_CACHE = EVAL_DIR / "criteria_cache.json"
JUDGMENTS = EVAL_DIR / "judgments.json"
LIMIT = 30
SEED = 0.42
JUDGE_VERSION = "v1"  # bump after changing JUDGE_INSTRUCTIONS, so old ratings are not reused
MODES = {"off": False, "on": True}  # semantic search

JUDGE_INSTRUCTIONS = """\
You judge how well music artists fit a playlist request. For each artist, answer with
its id and a score: 2 = fits the request well, 1 = partly fits, 0 = does not fit.
Judge from what you know about the artist; the genres and track titles are hints.
Judge the fit with the request only, not the artist's quality or fame.
"""

JUDGE_SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {"id": {"type": "INTEGER"}, "score": {"type": "INTEGER"}},
        "required": ["id", "score"],
    },
}


@dataclass(frozen=True)
class EvalPrompt:
    text: str
    kind: str
    genres: list[str] = field(default_factory=list)
    artists: list[str] = field(default_factory=list)
    avoid_genres: list[str] = field(default_factory=list)


def load_prompts(path: Path = PROMPTS) -> list[EvalPrompt]:
    with open(path, "rb") as f:
        return [EvalPrompt(**p) for p in tomllib.load(f)["prompt"]]


def check(conn, prompts: list[EvalPrompt]) -> list[str]:
    """Names in the prompts that the catalog does not have."""
    missing = []
    for p in prompts:
        for g in p.genres + p.avoid_genres:
            if not conn.execute("SELECT 1 FROM track_genres WHERE name = %s", (g,)).fetchone():
                missing.append(f"{p.text}: genre {g!r}")
        for a in p.artists:
            if not conn.execute("SELECT 1 FROM track_artists WHERE key = name_key(%s)", (a,)).fetchone():
                missing.append(f"{p.text}: artist {a!r}")
    return missing


def score(prompt: EvalPrompt, rows: list[dict], ratings: dict[str, int] | None = None) -> dict:
    """The rule-based scores of one playlist, plus the judge's when ratings are given."""
    n = len(rows)

    def share(genres: list[str]) -> float | None:
        if not genres or not n:
            return None
        wanted = set(genres)
        return sum(bool(wanted & set(r["genres"])) for r in rows) / n

    found = {r["artist"].casefold() for r in rows}
    result = {
        "tracks": n,
        "artists": len({r["artist"] for r in rows}),
        "genre_fit": share(prompt.genres),
        "artist_recall": (
            sum(a.casefold() in found for a in prompt.artists) / len(prompt.artists) if prompt.artists else None
        ),
        "avoided": share(prompt.avoid_genres),
        "judge": None,
    }
    if ratings is not None and n:
        rated = [ratings[r["artist"]] for r in rows if r["artist"] in ratings]
        result["judge"] = sum(rated) / len(rated) if rated else None
    return result


def cached_criteria(prompts: list[EvalPrompt], refresh: bool) -> dict[str, PromptCriteria | None]:
    cache = json.loads(CRITERIA_CACHE.read_text()) if CRITERIA_CACHE.exists() else {}
    out = {}
    for p in prompts:
        entry = cache.get(p.text)
        if refresh or entry is None or entry["model"] != settings.gemini_model:
            criteria = parse_prompt(p.text)
            if criteria is not None:  # a failure is often transient: do not cache it
                cache[p.text] = entry = {"model": settings.gemini_model, "criteria": criteria.model_dump()}
        out[p.text] = PromptCriteria(**entry["criteria"]) if entry else None
    CRITERIA_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return out


def judge_body(prompt: str, artists: list[dict]) -> dict:
    lines = [
        f"{i}. {a['artist']} | genres: {', '.join(a['genres']) or 'unknown'} | tracks: {'; '.join(a['titles'])}"
        for i, a in enumerate(artists)
    ]
    return {
        "systemInstruction": {"parts": [{"text": JUDGE_INSTRUCTIONS}]},
        "contents": [{"role": "user", "parts": [{"text": f"Request: {prompt}\n\nArtists:\n" + "\n".join(lines)}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseSchema": JUDGE_SCHEMA, "temperature": 0},
    }


def judge(client: httpx.Client, prompt: str, playlists: list[list[dict]], cache: dict, model: str) -> dict[str, int]:
    """Ratings of every artist in the playlists, asking Gemini only about unrated ones."""
    key = f"{model}|{JUDGE_VERSION}|{prompt}"
    ratings = cache.setdefault(key, {})
    artists: dict[str, dict] = {}
    for rows in playlists:
        for r in rows:
            a = artists.setdefault(r["artist"], {"artist": r["artist"], "genres": r["genres"], "titles": []})
            if len(a["titles"]) < 3:
                a["titles"].append(r["title"])
    todo = [a for name, a in artists.items() if name not in ratings]
    if todo:
        for item in generate_json(client, judge_body(prompt, todo), model):
            if 0 <= item["id"] < len(todo):
                ratings[todo[item["id"]]["artist"]] = max(0, min(2, int(item["score"])))
    return ratings


def mean(values) -> float | None:
    values = [v for v in values if v is not None]
    return statistics.fmean(values) if values else None


def fmt(value: float | None, digits: int = 2) -> str:
    return "  -  " if value is None else f"{value:.{digits}f}"


METRICS = ("genre_fit", "artist_recall", "avoided", "judge", "artists")


def report(prompts: list[EvalPrompt], results: dict, modes: list[str]) -> None:
    head = "  ".join(f"{m:>13}" for m in METRICS)
    print(f"{'prompt':44} mode  {head}")
    for p in prompts:
        for m in modes:
            r = results[p.text][m]
            cells = "  ".join(f"{fmt(r[k], 0 if k == 'artists' else 2):>13}" for k in METRICS)
            print(f"{p.text[:44]:44} {m:4}  {cells}")
    print("\nMeans (a metric is averaged over the prompts that define it)")
    kinds = list(dict.fromkeys(p.kind for p in prompts))
    for group in ["all", *kinds]:
        chosen = [p for p in prompts if group in ("all", p.kind)]
        for m in modes:
            cells = "  ".join(f"{fmt(mean(results[p.text][m][k] for p in chosen)):>13}" for k in METRICS)
            print(f"{group + f' ({len(chosen)})':44} {m:4}  {cells}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="only report names missing from the catalog")
    parser.add_argument("--modes", default="off,on", help="semantic search modes to run (off, on)")
    parser.add_argument("--no-judge", action="store_true", help="skip the Gemini judge")
    parser.add_argument("--judge-model", default=None, help="Gemini model for the judge (default GEMINI_MODEL)")
    parser.add_argument("--refresh-criteria", action="store_true", help="parse every prompt with Gemini again")
    parser.add_argument("--out", type=Path, help="also write the playlists and scores as JSON")
    args = parser.parse_args()
    prompts = load_prompts()
    modes = [m.strip() for m in args.modes.split(",")]

    with connect(settings.database_url, row_factory=dict_row) as conn:
        if args.check:
            missing = check(conn, prompts)
            print("\n".join(missing) or f"All names in {len(prompts)} prompts are in the catalog.")
            return
        register_vector(conn)
        criteria = cached_criteria(prompts, args.refresh_criteria)
        playlists: dict[str, dict[str, list[dict]]] = defaultdict(dict)
        for p in prompts:
            for m in modes:
                conn.execute("SELECT setseed(%s)", (SEED,))
                embedder = get_embedder() if MODES[m] else None
                playlists[p.text][m] = playlist_tracks(conn, p.text, criteria[p.text], LIMIT, embedder)

    judge_model = args.judge_model or settings.gemini_model
    ratings: dict[str, dict[str, int]] = {}
    if not args.no_judge:
        cache = json.loads(JUDGMENTS.read_text()) if JUDGMENTS.exists() else {}
        with httpx.Client() as client:
            for p in prompts:
                ratings[p.text] = judge(client, p.text, list(playlists[p.text].values()), cache, judge_model)
        JUDGMENTS.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True) + "\n")

    results = {
        p.text: {m: score(p, playlists[p.text][m], ratings.get(p.text)) for m in modes} for p in prompts
    }
    report(prompts, results, modes)
    if args.out:
        args.out.write_text(json.dumps({
            "criteria": {t: c.model_dump() if c else None for t, c in criteria.items()},
            "results": results,
            "playlists": {t: {m: [dict(r, score=float(r["score"])) for r in rows] for m, rows in by_mode.items()}
                          for t, by_mode in playlists.items()},
        }, ensure_ascii=False, indent=1))
    top = Counter(r["artist"] for by_mode in playlists.values() for rows in by_mode.values() for r in rows)
    print(f"\nMost frequent artists across all playlists: {', '.join(a for a, _ in top.most_common(8))}")


if __name__ == "__main__":
    main()
