"""Embed the downloaded previews with one model, and time it on this machine's CPU.

Writes .cache/data/emb_<model>.npz (`ids`, `vectors`) and bench_<model>.json:

- load_s: loading the model
- decode_s, audio_s: per preview, median and p90, decoding and resampling vs embedding
- text_ms: one query at a time, as at search time, median and p90 over the eval prompts
- peak_rss_gb: the process's peak memory
- params_m: parameters, millions

Resumes: previews already in the .npz are skipped. `--limit N` embeds at most N new
previews, for a quick benchmark.

    uv run python embed.py --model clap --limit 50
    uv run python embed.py --model clap
"""

import argparse
import resource
import sys
import time

import numpy as np

import common
from common import DATA, PREVIEW_INDEX, preview_path, read_json, write_json
from text_audio_models import MODELS

SAVE_EVERY = 200


def percentiles(values: list[float]) -> dict:
    if not values:
        return {}
    return {"median": float(np.median(values)), "p90": float(np.percentile(values, 90)), "n": len(values)}


def peak_rss_gb() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / 2**30 if sys.platform == "darwin" else rss / 2**20  # bytes on macOS, KB on Linux


def load_vectors(path) -> dict[str, np.ndarray]:
    if not path.exists():
        return {}
    data = np.load(path)
    return dict(zip(data["ids"].tolist(), data["vectors"]))


def save_vectors(path, vectors: dict[str, np.ndarray]) -> None:
    ids = sorted(vectors)
    tmp = path.with_suffix(".tmp.npz")
    np.savez(tmp, ids=np.array(ids), vectors=np.stack([vectors[i] for i in ids]).astype(np.float32))
    tmp.replace(path)


def text_latency(model, texts: list[str]) -> list[float]:
    model.embed_texts(texts[:1])  # warm-up
    times = []
    for t in texts:
        start = time.perf_counter()
        model.embed_texts([t])
        times.append((time.perf_counter() - start) * 1000)
    return times


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", choices=sorted(MODELS), required=True)
    parser.add_argument("--limit", type=int, help="embed at most this many new previews")
    args = parser.parse_args()

    start = time.perf_counter()
    model = MODELS[args.model]()
    load_s = time.perf_counter() - start
    params = sum(p.numel() for p in model.model.parameters()) / 1e6

    out = DATA / f"emb_{args.model}.npz"
    vectors = load_vectors(out)
    index = read_json(PREVIEW_INDEX, {})
    todo = [sid for sid, r in sorted(index.items())
            if r["status"] == "ok" and sid not in vectors and preview_path(sid).exists()]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{args.model}: {params:.0f}M parameters, loaded in {load_s:.1f}s; {len(todo)} previews to embed")

    decode, embed, failed = [], [], 0
    for n, sid in enumerate(todo, 1):
        try:
            t0 = time.perf_counter()
            audio = model.load_audio(preview_path(sid))
            t1 = time.perf_counter()
            vectors[sid] = model.embed_audio(audio)
            t2 = time.perf_counter()
        except Exception as exc:  # noqa: BLE001 -- an undecodable preview is skipped
            failed += 1
            print(f"{sid}: {exc}")
            continue
        if n > 1:  # the first call includes warm-up
            decode.append(t1 - t0)
            embed.append(t2 - t1)
        if n % SAVE_EVERY == 0:
            save_vectors(out, vectors)
            print(f"{n}/{len(todo)}: {np.median(embed):.2f}s per preview")
    if vectors:
        save_vectors(out, vectors)

    prompts = list(read_json(common.CANDIDATES, {}))
    texts = prompts or ["dark trip hop with breathy female vocals"] * 20
    bench = {
        "model": args.model,
        "params_m": round(params, 1),
        "dims": int(next(iter(vectors.values())).shape[0]) if vectors else None,
        "load_s": round(load_s, 2),
        "decode_s": percentiles(decode),
        "audio_s": percentiles(embed),
        "text_ms": percentiles(text_latency(model, texts)),
        "peak_rss_gb": round(peak_rss_gb(), 2),
        "embedded": len(vectors),
        "failed": failed,
    }
    path = DATA / f"bench_{args.model}.json"
    previous = read_json(path, {})
    if previous.get("audio_s", {}).get("n", 0) > bench["audio_s"].get("n", 0):
        bench["audio_s"], bench["decode_s"] = previous["audio_s"], previous["decode_s"]  # keep the larger sample
    write_json(path, bench)
    print(bench)


if __name__ == "__main__":
    main()
