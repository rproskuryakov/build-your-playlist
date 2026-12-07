import json

import httpx

from app import index_artists
from app.embeddings import artist_document
from app.index_artists import (
    ARTISTS_SQL,
    FIELDS,
    MAX_TAGS,
    describe,
    facts_text,
    listener_tags,
    request_body,
    version,
)

ARTIST = {
    "spotify_id": "a1", "name": "Goldmund", "followers": 96844, "genres": ["ambient", "compositional ambient"],
    "first_year": 2005, "last_year": 2022, "releases": ["Corduroy Road", "All Will Prosper"],
    "similar_artists": ["Library Tapes", "Helios"],
}
DESCRIPTION = {f: f"{f} words" for f in FIELDS}


def gemini_reply(description):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(description)}]}}]})


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_facts_text_carries_the_profile_facts():
    text = facts_text(ARTIST)
    assert "Artist: Goldmund" in text and "Release years: 2005-2022" in text
    assert "Releases: Corduroy Road; All Will Prosper" in text and "Similar artists: Library Tapes, Helios" in text


def test_facts_text_handles_missing_facts():
    text = facts_text(ARTIST | {"followers": None, "first_year": 2010, "last_year": 2010, "similar_artists": []})
    assert "Followers: unknown" in text and "Release years: 2010\n" in text and "Similar artists: unknown" in text


def test_request_asks_for_every_field_as_structured_output():
    config = request_body(ARTIST)["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseSchema"]["required"] == list(FIELDS)


def test_describe_returns_the_fields(monkeypatch):
    monkeypatch.setattr(index_artists.settings, "gemini_api_key", "key")
    assert describe(client(lambda request: gemini_reply(DESCRIPTION | {"extra": "x"})), ARTIST) == DESCRIPTION


def test_describe_waits_out_rate_limits(monkeypatch):
    waits = []
    monkeypatch.setattr(index_artists.time, "sleep", waits.append)
    replies = iter([httpx.Response(429, json={"error": {"details": [{"retryDelay": "3s"}]}}), gemini_reply(DESCRIPTION)])
    assert describe(client(lambda request: next(replies)), ARTIST) == DESCRIPTION
    assert waits == [4.0]


def test_artist_document_leaves_out_the_name():
    doc = artist_document(["ambient"], DESCRIPTION | {"mood": "calm, wistful"})
    assert doc.startswith("title: none | text: Genres: ambient.") and "Mood: calm, wistful." in doc
    assert "Goldmund" not in doc


def test_facts_text_adds_listener_tags_without_noise():
    artist = ARTIST | {"tags": ["ambient", "favorites", "goldmund", "piano", "my favourite songs", "melancholy"]}
    assert facts_text(artist).endswith("\nListener tags: ambient, piano, melancholy")


def test_facts_text_leaves_out_the_tags_line_without_tags():
    assert "Listener tags" not in facts_text(ARTIST) and "Listener tags" not in facts_text(ARTIST | {"tags": []})


def test_listener_tags_keep_at_most_max_tags():
    assert len(listener_tags(ARTIST | {"tags": [f"tag {i}" for i in range(30)]})) == MAX_TAGS


def test_tagged_artists_carry_their_own_version():
    assert version(tagged=True) == version() + "+tags"
    assert "artist_tags" in ARTISTS_SQL and "%(tagged_version)s ELSE %(version)s" in ARTISTS_SQL
