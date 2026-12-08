"""Turn a free-text playlist prompt into structured criteria with Gemini.

Gemini answers with JSON constrained by RESPONSE_SCHEMA (structured output), so the
reply parses straight into `PromptCriteria`. `parse_prompt` returns None when there is
no API key or the call fails, and the caller falls back to full-text search.
"""

import logging
import threading
import time
from collections import OrderedDict

import httpx
from pydantic import BaseModel, Field, ValidationError

from .config import settings

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 503}
RETRY_DELAY_S = 0.5

API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

INSTRUCTIONS = """\
You turn a request for a music playlist into search criteria for a catalog of Spotify
tracks tagged with Every Noise at Once genre names (lowercase, e.g. "french hip hop",
"icelandic folk", "dark techno", "classic city pop").

- genres: up to 8 genres in that naming style that fit the request, most fitting first.
  Prefer specific genres, and add broader ones when the request is vague.
- artists: up to 8 artists the playlist should sound like: the ones the request names,
  then well-known artists typical of the requested style.
- moods: up to 5 short mood or setting words from the request (e.g. "melancholic",
  "rainy", "workout"). Leave it empty when the request names none.
- tempo_min, tempo_max: a tempo range in BPM, only when the request states or clearly
  implies a tempo (e.g. "running" 150-180, "slow dance" 60-90, "around 120 bpm" 115-125).
  Use null for both otherwise; most requests imply none.
- sound: one short description of how the requested music sounds, the way a caption
  describes a song: genre or style, mood, tempo and energy, instruments, vocals,
  production and era. Keep every musical detail the request gives and add the typical
  ones it implies. Name no artists or songs. At most 30 words.
"""


MIN_TEMPO, MAX_TEMPO = 40, 250  # BPM; outside this a parsed bound is dropped


class PromptCriteria(BaseModel):
    genres: list[str] = Field(default_factory=list)
    artists: list[str] = Field(default_factory=list)
    moods: list[str] = Field(default_factory=list)
    tempo_min: float | None = None
    tempo_max: float | None = None
    sound: str = ""  # a caption of the music, for the track reranker (app/track_rerank.py)

    @property
    def tempo(self) -> tuple[float, float] | None:
        """The tempo range, when the prompt implies one: (low, high), open ends filled in."""
        if self.tempo_min is None and self.tempo_max is None:
            return None
        return (self.tempo_min or MIN_TEMPO, self.tempo_max or MAX_TEMPO)


RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "genres": {"type": "ARRAY", "items": {"type": "STRING"}},
        "artists": {"type": "ARRAY", "items": {"type": "STRING"}},
        "moods": {"type": "ARRAY", "items": {"type": "STRING"}},
        "tempo_min": {"type": "NUMBER", "nullable": True},
        "tempo_max": {"type": "NUMBER", "nullable": True},
        "sound": {"type": "STRING"},
    },
    "required": ["genres", "artists", "moods", "sound"],
    "propertyOrdering": ["genres", "artists", "moods", "tempo_min", "tempo_max", "sound"],
}


def request_body(prompt: str) -> dict:
    return {
        "systemInstruction": {"parts": [{"text": INSTRUCTIONS}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
            "temperature": 0.2,
        },
    }


def _dedupe(items) -> list[str]:
    """Stripped, non-empty, first occurrence kept."""
    return list(dict.fromkeys(s.strip() for s in items if s.strip()))


def _bpm(value: float | None) -> float | None:
    """A plausible BPM, or None."""
    return value if value is not None and MIN_TEMPO <= value <= MAX_TEMPO else None


def criteria_from_response(data: dict) -> PromptCriteria:
    """The criteria in a generateContent response; raises on an empty or malformed reply."""
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    criteria = PromptCriteria.model_validate_json(text)
    low, high = _bpm(criteria.tempo_min), _bpm(criteria.tempo_max)
    if low is not None and high is not None and low > high:
        low, high = high, low
    return PromptCriteria(
        genres=_dedupe(s.lower() for s in criteria.genres),
        artists=_dedupe(criteria.artists),
        moods=_dedupe(s.lower() for s in criteria.moods),
        tempo_min=low,
        tempo_max=high,
        sound=" ".join(criteria.sound.split()),
    )


CACHE_SIZE = 1000
_cache: OrderedDict[str, PromptCriteria] = OrderedDict()
_cache_lock = threading.Lock()


def cache_key(prompt: str) -> str:
    """Prompts that differ only in case and spacing parse the same."""
    return " ".join(prompt.lower().split())


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def parse_prompt(prompt: str, client: httpx.Client | None = None) -> PromptCriteria | None:
    """Parse `prompt`, reusing an earlier answer for the same prompt.

    The example prompts on the page are the most common requests, so repeats skip Gemini.
    Failures are not cached: the next request tries Gemini again.
    """
    if not settings.gemini_api_key:
        return None
    key = cache_key(prompt)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key].model_copy(deep=True)
    criteria = _parse_uncached(prompt, client)
    if criteria is not None:
        with _cache_lock:
            _cache[key] = criteria.model_copy(deep=True)
            while len(_cache) > CACHE_SIZE:
                _cache.popitem(last=False)
    return criteria


def _parse_uncached(prompt: str, client: httpx.Client | None) -> PromptCriteria | None:
    if client is None:
        with httpx.Client() as own_client:
            return _parse_uncached(prompt, own_client)
    try:
        response = _post(client, prompt)
        if response.status_code in RETRY_STATUSES:  # overloaded or rate limited: often brief
            time.sleep(RETRY_DELAY_S)
            response = _post(client, prompt)
        response.raise_for_status()
        return criteria_from_response(response.json())
    except (httpx.HTTPError, KeyError, IndexError, ValidationError, ValueError) as exc:
        log.warning("Gemini prompt parsing failed, falling back to full-text search: %s", exc)
        return None


def _post(client: httpx.Client, prompt: str) -> httpx.Response:
    return client.post(
        API_URL.format(model=settings.gemini_model),
        headers={"x-goog-api-key": settings.gemini_api_key},
        json=request_body(prompt),
        timeout=settings.gemini_timeout_s,
    )
