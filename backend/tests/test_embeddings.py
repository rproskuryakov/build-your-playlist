import json

import httpx
import pytest

from app import embeddings
from app.embeddings import GeminiEmbedder, query_text, retry_delay_s, track_document


def reply(texts):
    return httpx.Response(200, json={"embeddings": [{"values": [float(len(t))]} for t in texts]})


def texts_of(request):
    return [r["content"]["parts"][0]["text"] for r in json.loads(request.content)["requests"]]


def embedder(handler):
    return GeminiEmbedder("gemini-embedding-2", "key", 384, httpx.Client(transport=httpx.MockTransport(handler)))


def test_query_uses_the_search_result_task_prefix_and_dimension():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content)["requests"][0])
        return reply(texts_of(request))

    embedder(handler).embed_query("rap français")
    assert seen[0]["content"]["parts"][0]["text"] == "task: search result | query: rap français"
    assert seen[0]["output_dimensionality"] == 384
    assert seen[0]["model"] == "models/gemini-embedding-2"


def test_documents_are_sent_in_batches_of_100_and_returned_in_order():
    sizes = []

    def handler(request):
        sizes.append(len(texts_of(request)))
        return reply(texts_of(request))

    texts = ["x" * (i % 7 + 1) for i in range(250)]
    vectors = embedder(handler).embed_documents(texts)
    assert sorted(sizes) == [50, 100, 100]
    assert vectors == [[float(len(t))] for t in texts]


def test_rate_limited_requests_are_retried_after_the_given_delay(monkeypatch):
    waits = []
    monkeypatch.setattr(embeddings.time, "sleep", waits.append)
    replies = iter([httpx.Response(429, json={"error": {"details": [{"retryDelay": "15s"}]}}), None])

    def handler(request):
        return next(replies) or reply(texts_of(request))

    assert embedder(handler).embed_documents(["a"]) == [[1.0]]
    assert waits == [16.0]


def test_query_gives_up_after_one_retry(monkeypatch):
    monkeypatch.setattr(embeddings.time, "sleep", lambda s: None)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(503, json={})

    with pytest.raises(httpx.HTTPStatusError):
        embedder(handler).embed_query("anything")
    assert len(calls) == 2


def test_retry_delay_backs_off_without_a_hint():
    assert retry_delay_s(httpx.Response(503, text="{}"), attempt=3) == 8.0


def test_formats_follow_the_asymmetric_retrieval_pair():
    assert query_text("x") == "task: search result | query: x"
    assert track_document("Blue", "Ásgeir", ["icelandic folk"]) == (
        "title: Blue | text: Blue by Ásgeir. Genres: icelandic folk"
    )


def test_dropped_connections_are_retried(monkeypatch):
    monkeypatch.setattr(embeddings.time, "sleep", lambda s: None)
    replies = iter([httpx.ConnectError("offline"), None])

    def handler(request):
        outcome = next(replies)
        if outcome:
            raise outcome
        return reply(texts_of(request))

    assert embedder(handler).embed_documents(["abc"]) == [[3.0]]


def test_pacer_spaces_requests_by_their_text_count(monkeypatch):
    clock = [100.0]
    waits = []
    monkeypatch.setattr(embeddings.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(embeddings.time, "sleep", waits.append)
    pacer = embeddings.Pacer(per_minute=600)  # 10 texts a second
    pacer.wait(100)  # goes now
    pacer.wait(100)  # after the first 100 texts' 10s
    pacer.wait(50)
    assert waits == [10.0, 20.0]
