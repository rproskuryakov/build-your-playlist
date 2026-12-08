"""The three text-audio models compared as track rerankers, behind one interface.

Each model maps a preview (an audio file) and a text into one shared space. Every
embedding is L2-normalized, so a dot product is the cosine similarity. A 30-second
preview is cut into the model's own clip length and the clip embeddings averaged.

- clap: LAION-CLAP, `laion/larger_clap_music` (Apache-2.0), 48 kHz, 10 s clips, 512 dims.
- mulan: MuQ-MuLan, `OpenMuQ/MuQ-MuLan-large` (CC BY-NC 4.0), 24 kHz, 10 s clips, 512 dims.
- ttmrpp: TTMR++ (Doh et al., ICASSP 2024), 22.05 kHz, 10 s clips, 128 dims. Code from
  github.com/seungheondoh/music-text-representation-pp (MIT), cloned to .cache/ttmrpp;
  weights from huggingface.co/seungheondoh/ttmr-pp.
"""

import subprocess
import sys
import urllib.request
from pathlib import Path

import librosa
import numpy as np
import torch

HERE = Path(__file__).resolve().parent
CACHE = HERE / ".cache"
TTMRPP_REPO = "https://github.com/seungheondoh/music-text-representation-pp.git"
TTMRPP_COMMIT = "4bc7aa788886ed98d3936433976b79f033dfe494"
TTMRPP_WEIGHTS = "https://huggingface.co/seungheondoh/ttmr-pp/resolve/main/ttmrpp_resnet_roberta"


def _normalize(x: np.ndarray) -> np.ndarray:
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


def _clips(audio: np.ndarray, sr: int, secs: float = 10) -> np.ndarray:
    """Whole clips of `secs`; a preview shorter than one clip is padded to one."""
    n = int(sr * secs)
    if len(audio) < n:
        audio = np.pad(audio, (0, n - len(audio)))
    k = len(audio) // n
    return np.stack(np.split(audio[: k * n], k)).astype(np.float32)


class TextAudioModel:
    name: str
    sr: int

    def load_audio(self, path: Path) -> np.ndarray:
        audio, _ = librosa.load(path, sr=self.sr, mono=True)
        return audio

    def embed_audio(self, audio: np.ndarray) -> np.ndarray:
        raise NotImplementedError

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        raise NotImplementedError


class Clap(TextAudioModel):
    name, sr = "clap", 48000
    checkpoint = "laion/larger_clap_music"

    def __init__(self):
        from transformers import ClapModel, ClapProcessor

        self.model = ClapModel.from_pretrained(self.checkpoint).eval()
        self.processor = ClapProcessor.from_pretrained(self.checkpoint)

    @staticmethod
    def _tensor(out) -> torch.Tensor:
        # Older transformers return the projection itself, newer ones a model output.
        return out if isinstance(out, torch.Tensor) else out.pooler_output

    @torch.no_grad()
    def embed_audio(self, audio: np.ndarray) -> np.ndarray:
        clips = list(_clips(audio, self.sr))
        inputs = self.processor.feature_extractor(clips, sampling_rate=self.sr, return_tensors="pt")
        emb = self._tensor(self.model.get_audio_features(**inputs)).numpy()
        return _normalize(_normalize(emb).mean(axis=0))

    @torch.no_grad()
    def embed_texts(self, texts: list[str]) -> np.ndarray:
        inputs = self.processor.tokenizer(texts, padding=True, return_tensors="pt")
        return _normalize(self._tensor(self.model.get_text_features(**inputs)).numpy())


class MuLan(TextAudioModel):
    name, sr = "mulan", 24000
    checkpoint = "OpenMuQ/MuQ-MuLan-large"

    def __init__(self):
        from muq import MuQMuLan

        self.model = MuQMuLan.from_pretrained(self.checkpoint).eval()
        # muq builds its conformer from an EasyDict, which lacks the attention
        # setting transformers 5 reads when it builds the mask
        for module in self.model.modules():
            config = getattr(module, "config", None)
            if type(config).__name__ == "EasyDict" and "_attn_implementation" not in config:
                config._attn_implementation = "eager"

    @torch.no_grad()
    def embed_audio(self, audio: np.ndarray) -> np.ndarray:
        clips = torch.from_numpy(_clips(audio, self.sr))
        emb = self.model(wavs=clips).numpy()
        return _normalize(_normalize(emb).mean(axis=0))

    @torch.no_grad()
    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return _normalize(self.model(texts=texts).numpy())


class TTMRpp(TextAudioModel):
    name, sr = "ttmrpp", 22050

    def __init__(self):
        repo = CACHE / "ttmrpp"
        if not repo.exists():
            subprocess.run(["git", "clone", "-q", TTMRPP_REPO, str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "checkout", "-q", TTMRPP_COMMIT], check=True)
        sys.path.insert(0, str(repo))
        from mtrpp.model.dual_encoder import DualEncoderModel
        from omegaconf import OmegaConf

        weights = CACHE / "ttmrpp_weights"
        weights.mkdir(parents=True, exist_ok=True)
        for ext in ("pth", "yaml"):
            if not (weights / f"model.{ext}").exists():
                urllib.request.urlretrieve(f"{TTMRPP_WEIGHTS}.{ext}", weights / f"model.{ext}")
        # As mtrpp.utils.eval_utils.load_ttmr_pp, without that module's training imports.
        c = OmegaConf.load(weights / "model.yaml")
        self.model = DualEncoderModel(
            text_arch=c.text_arch, n_mels=c.n_mels, n_fft=c.n_fft, hop_size=c.hop_size, width=c.width,
            head=c.n_heads, sr=c.sr, duration=c.duration, max_length=c.max_length, audio_dim=c.audio_dim,
            text_dim=c.text_dim, mlp_dim=c.mlp_dim, temperature=c.temperature,
        )
        state = torch.load(weights / "model.pth", map_location="cpu")["state_dict"]
        self.model.load_state_dict(state)
        self.model.eval()

    def load_audio(self, path: Path) -> np.ndarray:
        audio = super().load_audio(path)
        return (np.clip(audio, -1, 1) * 32767).astype(np.int16).astype(np.float32) / 32767  # as the authors' loader

    @torch.no_grad()
    def embed_audio(self, audio: np.ndarray) -> np.ndarray:
        emb = self.model.audio_forward(torch.from_numpy(_clips(audio, self.sr))).numpy()
        return _normalize(_normalize(emb).mean(axis=0))

    @torch.no_grad()
    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return _normalize(self.model.text_forward(texts).numpy())


MODELS = {m.name: m for m in (Clap, MuLan, TTMRpp)}
