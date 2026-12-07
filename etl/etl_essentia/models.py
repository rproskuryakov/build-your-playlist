"""The Essentia models that tag a preview, and how their outputs become `track_audio` rows.

All classifiers except the arousal/valence one run on Discogs-EffNet embeddings, so the
audio passes through EffNet once and each head is cheap. Arousal and valence come from
the DEAM head on MusiCNN embeddings. On an M1 Pro a 30-second preview takes 1 to 1.5 s, for example:
0.6 s for EffNet, 0.15 s for the heads, 0.4 s for MusiCNN and DEAM.

`tonal_atonal` is left out: it called a plainly tonal song atonal at 0.99. So are the
MTG-Jamendo genre and top-50 heads, which repeat the Discogs styles more coarsely.

Models are downloaded from essentia.upf.edu into `models_dir` on first use. They are
licensed CC BY-NC-SA 4.0 (non-commercial). Essentia (`essentia-tensorflow`, the
`audio` dependency group) is imported only when a Tagger is made, so the rest of this
module works without it.
"""

import json
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

BASE_URL = "https://essentia.upf.edu/models"
SAMPLE_RATE = 16000
MODEL_VERSION = "discogs-effnet-bs64-1+deam-msd-musicnn-2"

EFFNET = "feature-extractors/discogs-effnet/discogs-effnet-bs64-1"
MUSICNN = "feature-extractors/musicnn/msd-musicnn-1"
AROUSAL_VALENCE = "classification-heads/deam/deam-msd-musicnn-2"


def _head(name: str, file: str | None = None) -> str:
    return f"classification-heads/{name}/{file or name}-discogs-effnet-1"


# track_audio column -> (model, the class whose probability is stored)
BINARY = {
    "danceable": (_head("danceability"), "danceable"),
    "aggressive": (_head("mood_aggressive"), "aggressive"),
    "happy": (_head("mood_happy"), "happy"),
    "party": (_head("mood_party"), "party"),
    "relaxed": (_head("mood_relaxed"), "relaxed"),
    "sad": (_head("mood_sad"), "sad"),
    "acoustic": (_head("mood_acoustic"), "acoustic"),
    "electronic": (_head("mood_electronic"), "electronic"),
    "voice": (_head("voice_instrumental"), "voice"),
    "female": (_head("gender"), "female"),
    "bright": (_head("timbre"), "bright"),
    "reverb": (_head("nsynth_reverb"), "wet"),
}

# track_audio column -> single-output regression model
REGRESSION = {
    "approachability": _head("approachability", "approachability_regression"),
    "engagement": _head("engagement", "engagement_regression"),
}


@dataclass(frozen=True)
class LabelHead:
    model: str
    top: int  # keep at most this many labels per track
    floor: float  # and only those scoring at least this


# track_audio_labels.source -> multi-label head. The Jamendo heads are sigmoids whose
# scores run low (a clear trip-hop song topped its moods at 0.12), hence the lower floor.
LABELS = {
    "discogs": LabelHead(_head("genre_discogs400"), top=5, floor=0.1),
    "mood": LabelHead(_head("mtg_jamendo_moodtheme"), top=5, floor=0.05),
    "instrument": LabelHead(_head("mtg_jamendo_instrument"), top=5, floor=0.1),
}

SCORE_COLUMNS = (*BINARY, *REGRESSION, "valence", "arousal")


def all_models() -> list[str]:
    return [EFFNET, MUSICNN, AROUSAL_VALENCE, *(m for m, _ in BINARY.values()), *REGRESSION.values(),
            *(h.model for h in LABELS.values())]


def download_models(models_dir: Path) -> None:
    """Fetch each model's .pb and .json that models_dir lacks, through a .part file."""
    for model in all_models():
        for ext in ("pb", "json"):
            dest = models_dir / f"{model}.{ext}"
            if dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_suffix(f".{ext}.part")
            print(f"Downloading {model}.{ext}")
            urllib.request.urlretrieve(f"{BASE_URL}/{model}.{ext}", part)
            part.rename(dest)


def metadata(models_dir: Path, model: str) -> dict:
    return json.loads((models_dir / f"{model}.json").read_text())


def io_nodes(meta: dict) -> tuple[str, str]:
    """The input node and the 'predictions' output node named in a model's metadata."""
    schema = meta["schema"]
    output = next(o["name"] for o in schema["outputs"] if o.get("output_purpose") == "predictions")
    return schema["inputs"][0]["name"], output


@dataclass
class Analysis:
    scores: dict[str, float]  # SCORE_COLUMNS -> value
    labels: list[tuple[str, str, float]] = field(default_factory=list)  # (source, label, score)
    embedding: np.ndarray | None = None  # mean EffNet embedding, 1280 floats


def summarize(outputs: dict[str, np.ndarray], classes: dict[str, list[str]], embedding: np.ndarray) -> Analysis:
    """Turn each model's output averaged over the preview's frames into an Analysis.

    outputs and classes are keyed by model path; outputs[AROUSAL_VALENCE] holds the DEAM
    head's [valence, arousal] in the order its classes give.
    """
    scores: dict[str, float] = {}
    for column, (model, positive) in BINARY.items():
        scores[column] = float(outputs[model][classes[model].index(positive)])
    for column, model in REGRESSION.items():
        scores[column] = float(outputs[model][0])
    av = dict(zip(classes[AROUSAL_VALENCE], outputs[AROUSAL_VALENCE]))
    scores["valence"], scores["arousal"] = float(av["valence"]), float(av["arousal"])

    labels = []
    for source, head in LABELS.items():
        values, names = outputs[head.model], classes[head.model]
        for i in np.argsort(values)[::-1][: head.top]:
            if values[i] < head.floor:
                break
            labels.append((source, names[i], float(values[i])))
    return Analysis(scores=scores, labels=labels, embedding=embedding)


class Tagger:
    """Loads every model once; `analyze` then tags one audio file."""

    def __init__(self, models_dir: Path):
        import essentia

        essentia.log.infoActive = False
        essentia.log.warningActive = False
        import essentia.standard as es

        self._es = es
        download_models(models_dir)
        path = lambda m: str(models_dir / f"{m}.pb")
        self.effnet = es.TensorflowPredictEffnetDiscogs(graphFilename=path(EFFNET), output="PartitionedCall:1")
        self.musicnn = es.TensorflowPredictMusiCNN(graphFilename=path(MUSICNN), output="model/dense/BiasAdd")
        self.classes: dict[str, list[str]] = {}
        self.heads = {}
        effnet_heads = [m for m, _ in BINARY.values()] + list(REGRESSION.values()) + [h.model for h in LABELS.values()]
        for model in [*effnet_heads, AROUSAL_VALENCE]:
            meta = metadata(models_dir, model)
            inp, out = io_nodes(meta)
            self.classes[model] = meta["classes"]
            self.heads[model] = es.TensorflowPredict2D(graphFilename=path(model), input=inp, output=out)
        self.effnet_heads = effnet_heads

    def analyze(self, audio_path: Path) -> Analysis:
        audio = self._es.MonoLoader(filename=str(audio_path), sampleRate=SAMPLE_RATE, resampleQuality=4)()
        if len(audio) < SAMPLE_RATE * 5:
            raise ValueError(f"only {len(audio) / SAMPLE_RATE:.1f}s of audio")
        emb = self.effnet(audio)
        outputs = {m: self.heads[m](emb).mean(axis=0) for m in self.effnet_heads}
        outputs[AROUSAL_VALENCE] = self.heads[AROUSAL_VALENCE](self.musicnn(audio)).mean(axis=0)
        return summarize(outputs, self.classes, emb.mean(axis=0))
