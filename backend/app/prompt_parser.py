"""Turn a free-text playlist prompt into structured criteria with Gemini.

Gemini answers with JSON constrained by RESPONSE_SCHEMA (structured output), so the
reply parses straight into `PromptCriteria`. `parse_prompt` returns None when there is
no API key or the call fails, and the caller falls back to full-text search.
"""

import logging
import time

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
"""


class PromptCriteria(BaseModel):
    genres: list[str] = Field(default_factory=list)
    artists: list[str] = Field(default_factory=list)
    moods: list[str] = Field(default_factory=list)


RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "genres": {"type": "ARRAY", "items": {"type": "STRING"}},
        "artists": {"type": "ARRAY", "items": {"type": "STRING"}},
        "moods": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["genres", "artists", "moods"],
    "propertyOrdering": ["genres", "artists", "moods"],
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


def criteria_from_response(data: dict) -> PromptCriteria:
    """The criteria in a generateContent response; raises on an empty or malformed reply."""
    text = data["candidates"][0]["content"]["parts"][0]["text"]
    criteria = PromptCriteria.model_validate_json(text)
    return PromptCriteria(
        genres=_dedupe(s.lower() for s in criteria.genres),
        artists=_dedupe(criteria.artists),
        moods=_dedupe(s.lower() for s in criteria.moods),
    )


def parse_prompt(prompt: str, client: httpx.Client | None = None) -> PromptCriteria | None:
    if not settings.gemini_api_key:
        return None
    if client is None:
        with httpx.Client() as own_client:
            return parse_prompt(prompt, own_client)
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
