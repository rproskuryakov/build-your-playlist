from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_create_playlist_validates_prompt():
    assert client.post("/api/playlists", json={"prompt": ""}).status_code == 422
    assert client.post("/api/playlists", json={"prompt": "chill"}).json() == {"tracks": []}
