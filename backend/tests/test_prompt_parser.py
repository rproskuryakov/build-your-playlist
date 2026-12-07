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
