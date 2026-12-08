import json

import httpx
import pytest

from app import prompt_parser
from app.config import settings
from app.prompt_parser import PromptCriteria, parse_prompt


def gemini_reply(payload: dict) -> dict:
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")


def test_parse_prompt_sends_the_schema_and_cleans_the_reply():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers["x-goog-api-key"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=gemini_reply(
            {"genres": ["French Hip Hop ", "french hip hop", ""], "artists": [" IAM", "MC Solaar"], "moods": []}
        ))

    criteria = parse_prompt("90s french hip hop", client(handler))
    assert criteria == PromptCriteria(genres=["french hip hop"], artists=["IAM", "MC Solaar"], moods=[])
    assert seen["key"] == "test-key"
    assert seen["body"]["contents"][0]["parts"][0]["text"] == "90s french hip hop"
    assert seen["body"]["generationConfig"]["responseSchema"] == prompt_parser.RESPONSE_SCHEMA


@pytest.mark.parametrize("response", [
    httpx.Response(503, json={"error": {"message": "busy"}}),
    httpx.Response(200, json={"candidates": []}),
    httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}),
])
def test_parse_prompt_returns_none_on_failure(response):
    assert parse_prompt("anything", client(lambda request: response)) is None


def test_parse_prompt_returns_none_without_a_key(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    assert parse_prompt("anything", client(lambda request: pytest.fail("no request expected"))) is None


def test_parse_prompt_retries_once_when_gemini_is_overloaded(monkeypatch):
    monkeypatch.setattr(prompt_parser, "RETRY_DELAY_S", 0)
    replies = iter([
        httpx.Response(503, json={"error": {"message": "high demand"}}),
        httpx.Response(200, json=gemini_reply({"genres": ["boom bap"], "artists": [], "moods": []})),
    ])
    assert parse_prompt("boom bap", client(lambda request: next(replies))).genres == ["boom bap"]


def test_parse_prompt_gives_up_after_one_retry(monkeypatch):
    monkeypatch.setattr(prompt_parser, "RETRY_DELAY_S", 0)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json={})

    assert parse_prompt("anything", client(handler)) is None
    assert len(calls) == 2


def parse_tempo(tempo_min, tempo_max):
    reply = {"genres": [], "artists": [], "moods": [], "tempo_min": tempo_min, "tempo_max": tempo_max}
    return prompt_parser.criteria_from_response(gemini_reply(reply))


def test_tempo_range_is_parsed_and_absent_by_default():
    assert parse_tempo(150, 180).tempo == (150, 180)
    assert parse_tempo(None, None).tempo is None
    assert PromptCriteria().tempo is None


def test_tempo_range_fills_open_ends_swaps_reversed_bounds_and_drops_implausible_ones():
    assert parse_tempo(120, None).tempo == (120, prompt_parser.MAX_TEMPO)
    assert parse_tempo(180, 150).tempo == (150, 180)
    assert parse_tempo(5, 1000).tempo is None


def test_parse_prompt_caches_answers_but_not_failures():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(400)
        return httpx.Response(200, json=gemini_reply({"genres": ["boom bap"]}))

    c = client(handler)
    assert parse_prompt("Boom  bap", c) is None  # a failure is not cached
    first = parse_prompt("boom bap", c)
    first.genres.append("changed by a caller")
    assert parse_prompt("  BOOM bap ", c).genres == ["boom bap"]
    assert len(calls) == 2


def test_parse_prompt_keeps_the_sound_caption_on_one_line():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=gemini_reply(
            {"genres": [], "artists": [], "moods": [], "sound": " Soft piano,\n  rain on the window "}
        ))

    assert parse_prompt("rainy day", client(handler)).sound == "Soft piano, rain on the window"
    assert "sound" in prompt_parser.RESPONSE_SCHEMA["required"]
