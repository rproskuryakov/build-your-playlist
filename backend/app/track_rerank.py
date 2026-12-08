"""Second-stage track reranking with TTMR++ text embeddings.

TTMR++ (github.com/seungheondoh/music-text-representation-pp) embeds text and music into
one 128-dim space. Tracks' previews are embedded offline into `track_ttmr` (migration
0011); search embeds the prompt with the text tower alone, RoBERTa-base's first token
through a LayerNorm and a linear projection, and orders the best artists' tracks by
closeness to it (app/search.py). On the 42 eval prompts this raised a listening judge's
mean rating of the playlists from 1.13 to 1.37 of 2 (experiments/track_rerank).

The released checkpoint holds both towers (1.9 GB). `python -m app.track_rerank` cuts the
text tower out of it into TTMR_TEXT_DIR (about 500 MB: weights, RoBERTa's config and
tokenizer), so search loads nothing from the network. Needs the `rerank` dependency
group (torch, transformers): `uv sync --group rerank`. The code is MIT licensed; the
weights carry no stated licence.
"""

import argparse
import logging
import tempfile
import threading
import urllib.request
from functools import lru_cache
from pathlib import Path

from .config import settings
from .prompt_parser import PromptCriteria

log = logging.getLogger(__name__)

CHECKPOINT_URL = "https://huggingface.co/seungheondoh/ttmr-pp/resolve/main/ttmrpp_resnet_roberta.pth"
TEXT_ARCH = "roberta-base"
TEXT_DIM, DIM = 768, 128
MAX_LENGTH = 128  # tokens, as in training
MODEL_VERSION = "ttmrpp-resnet-roberta"  # track_ttmr.model_version of compatible track vectors
WEIGHTS = "text_tower.pt"


class TextEncoder:
    """The TTMR++ text tower: text to an L2-normalized 128-dim vector."""

    def __init__(self, directory: Path):
        import torch
        from transformers import AutoTokenizer, RobertaConfig, RobertaModel

        self._torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(directory)
        self.encoder = RobertaModel(RobertaConfig.from_pretrained(directory), add_pooling_layer=False)
        self.projector = torch.nn.Sequential(torch.nn.LayerNorm(TEXT_DIM), torch.nn.Linear(TEXT_DIM, DIM, bias=False))
        state = torch.load(directory / WEIGHTS, map_location="cpu")
        _load(self.encoder, state, "text_encoder.")
        _load(self.projector, state, "text_projector.")
        self.encoder.eval()
        self.projector.eval()
        self._lock = threading.Lock()  # one forward pass at a time; each already uses every core

    def embed(self, text: str) -> list[float]:
        torch = self._torch
        tokens = self.tokenizer([text], truncation=True, max_length=MAX_LENGTH, return_tensors="pt")
        with self._lock, torch.inference_mode():
            hidden = self.encoder(**tokens).last_hidden_state[:, 0, :]
            vector = torch.nn.functional.normalize(self.projector(hidden), dim=-1)
        return vector[0].tolist()


def _load(module, state: dict, prefix: str) -> None:
    """Load the checkpoint entries under `prefix`; every parameter must be among them."""
    own = {k.removeprefix(prefix): v for k, v in state.items() if k.startswith(prefix)}
    missing, _ = module.load_state_dict(own, strict=False)  # extra keys: buffers newer versions recompute
    if missing:
        raise ValueError(f"TTMR++ checkpoint lacks {prefix}{missing[0]} (and {len(missing) - 1} more)")


@lru_cache
def get_text_encoder() -> TextEncoder | None:
    """The text tower, loaded once; None, with a warning, when it cannot be loaded."""
    directory = Path(settings.ttmr_text_dir)
    try:
        return TextEncoder(directory)
    except Exception as exc:  # noqa: BLE001 -- missing weights or packages: search runs without reranking
        log.warning("TTMR++ text tower unavailable (%s), searching without track reranking: %s", directory, exc)
        return None


def rerank_text(prompt: str, criteria: PromptCriteria | None) -> str:
    """What the prompt's music sounds like, as Gemini rewrote it, or the prompt and its moods."""
    if criteria is not None and criteria.sound:
        return criteria.sound
    if criteria is not None and criteria.moods:
        return f"{prompt} (mood: {', '.join(criteria.moods)})"
    return prompt


def rerank_query(encoder: TextEncoder, prompt: str, criteria: PromptCriteria | None) -> list[float] | None:
    """The prompt's TTMR++ embedding; None when embedding fails."""
    try:
        return encoder.embed(rerank_text(prompt, criteria))
    except Exception as exc:  # noqa: BLE001 -- reranking is optional: search goes on without it
        log.warning("TTMR++ text embedding failed, searching without track reranking: %s", exc)
        return None


def export(directory: Path, checkpoint: Path | None) -> None:
    """Save the text tower of the TTMR++ checkpoint, with RoBERTa's config and tokenizer."""
    import torch
    from transformers import AutoTokenizer, RobertaConfig

    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        if checkpoint is None:
            checkpoint = Path(tmp) / "ttmrpp.pth"
            print(f"Downloading {CHECKPOINT_URL} (1.9 GB)")
            urllib.request.urlretrieve(CHECKPOINT_URL, checkpoint)
        state = torch.load(checkpoint, map_location="cpu")["state_dict"]
    text = {k: v for k, v in state.items() if k.startswith(("text_encoder.", "text_projector."))}
    torch.save(text, directory / WEIGHTS)
    RobertaConfig.from_pretrained(TEXT_ARCH).save_pretrained(directory)
    AutoTokenizer.from_pretrained(TEXT_ARCH).save_pretrained(directory)
    TextEncoder(directory).embed("test")  # fails here, not in search, if anything is missing
    print(f"Saved the TTMR++ text tower ({len(text)} tensors) to {directory}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export the TTMR++ text tower for search.")
    parser.add_argument("--out", type=Path, default=Path(settings.ttmr_text_dir))
    parser.add_argument("--checkpoint", type=Path, help="a downloaded ttmrpp_resnet_roberta.pth")
    args = parser.parse_args()
    export(args.out, args.checkpoint)


if __name__ == "__main__":
    main()
