import mongomock

from everynoise.failed_pages import FailedPageStore


def store():
    return FailedPageStore(mongomock.MongoClient()["t"]["failed_pages"])


def test_record_counts_attempts_and_resolve_removes():
    s = store()
    s.record("https://x/a", "boom", 403)
    s.record("https://x/a", "boom again", 403)
    assert s.col.find_one({"url": "https://x/a"})["attempts"] == 2
    assert s.pending() == ["https://x/a"]
    s.resolve("https://x/a")
    assert s.pending() == []


def test_pending_skips_pages_over_max_attempts():
    s = store()
    for _ in range(3):
        s.record("https://x/b", "err")
    assert s.pending(max_attempts=3) == []


def test_mongo_pipeline_upserts_by_name():
    import mongomock

    from everynoise.pipelines import MongoPipeline

    p = MongoPipeline("mongodb://unused", "t")
    p.col = mongomock.MongoClient()["t"]["genres"]
    p.process_item({"name": "pop", "x": 1}, None)
    p.process_item({"name": "pop", "x": 2}, None)
    docs = list(p.col.find())
    assert len(docs) == 1 and docs[0]["x"] == 2
