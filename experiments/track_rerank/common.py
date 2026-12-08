"""Paths, and access to the backend and ETL code this experiment reuses.

The experiment has its own environment (PyTorch and the models), so it imports the
backend (`app`) and ETL (`etl_essentia`, `etl_msd`) packages from their folders. The
backend reads `.env` relative to the working directory, so the working directory moves
to backend/ before `app` is imported; every path here is absolute.
"""

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BACKEND, ETL = REPO / "backend", REPO / "etl"
DATA = HERE / ".cache" / "data"
PREVIEWS = DATA / "previews"
CANDIDATES = DATA / "candidates.json"
PREVIEW_INDEX = DATA / "previews.json"

sys.path[:0] = [str(HERE), str(BACKEND), str(ETL)]
os.chdir(BACKEND)
DATA.mkdir(parents=True, exist_ok=True)
PREVIEWS.mkdir(exist_ok=True)


def read_json(path: Path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def write_json(path: Path, value) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    tmp.replace(path)


def preview_path(spotify_id: str) -> Path:
    return PREVIEWS / f"{spotify_id}.mp3"
