import httpx
import pytest
from fastapi.testclient import TestClient

from app import fixtures, spotify
from app.main import app, get_searcher
from app.search import build_tsquery

TRACK_ID = "35KiiILklye1JRRctaLUb4"
ROW = {"spotify_id": "abc", "title": "Night Drive", "artist": "Kavinsky", "genres": ["synthwave"], "preview_url": None}


@pytest.fixture
def client(monkeypatch):
    app.dependency_overrides[get_searcher] = lambda: lambda prompt, limit: [ROW]
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_playlist_validates_prompt(client):
    assert client.post("/api/playlists", json={"prompt": ""}).status_code == 422


def test_playlist_returns_camelcase_tracks(client):
    t = client.post("/api/playlists", json={"prompt": "late night drive"}).json()["tracks"][0]
    assert t["spotifyId"] == "abc" and t["genre"] == "synthwave"
    assert t["spotifyUrl"] == "https://open.spotify.com/track/abc"


def test_saving_requires_spotify_login(client):
    r = client.post("/api/spotify/playlists", json={"name": "x", "track_ids": [TRACK_ID]})
    assert r.status_code == 401 and r.json()["detail"]["login_url"] == "/api/spotify/login"


def test_login_503_without_credentials(client, monkeypatch):
    monkeypatch.setattr("app.main.settings.spotify_client_id", "")
    assert client.get("/api/spotify/login", follow_redirects=False).status_code == 503


def test_callback_rejects_bad_state(client):
    r = client.get("/api/spotify/callback?code=c&state=nope", follow_redirects=False)
    assert r.headers["location"].endswith("?spotify=denied")


def test_build_tsquery():
    assert build_tsquery("Late-night drive, drive!") == "late | night | drive"
    assert build_tsquery("!!!") == ""


def test_create_playlist_batches_and_returns_url():
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path))
        if req.url.path == "/v1/me":
            return httpx.Response(200, json={"id": "u1"})
        if req.url.path == "/v1/users/u1/playlists":
            return httpx.Response(201, json={"id": "p1", "external_urls": {"spotify": "https://open.spotify.com/playlist/p1"}})
        return httpx.Response(201, json={"snapshot_id": "s"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    url = spotify.create_playlist("tok", "n", "d", [f"t{i}" for i in range(150)], client=client)
    assert url.endswith("/playlist/p1")
    assert [c for c in calls if c[1].endswith("/tracks")] == [("POST", "/v1/playlists/p1/tracks")] * 2


def test_apple_music_503_without_credentials(client, monkeypatch):
    monkeypatch.setattr("app.apple_music.settings.apple_team_id", "")
    assert client.get("/api/apple-music/token").status_code == 503
    assert client.post("/api/apple-music/resolve", json={"tracks": [{"title": "a", "artist": "b"}]}).status_code == 503


def test_apple_developer_token_is_a_valid_es256_jwt(monkeypatch):
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    from app import apple_music

    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    for name, val in (("apple_team_id", "TEAM"), ("apple_key_id", "KEY"), ("apple_private_key", pem.replace("\n", "\\n"))):
        monkeypatch.setattr(f"app.apple_music.settings.{name}", val)
    apple_music._cache.update(token=None, exp=0.0)

    token = apple_music.developer_token()
    claims = jwt.decode(token, key.public_key(), algorithms=["ES256"])
    assert claims["iss"] == "TEAM" and jwt.get_unverified_header(token)["kid"] == "KEY"


def test_apple_resolve_maps_matches_and_misses():
    import httpx

    from app import apple_music

    def handler(req: httpx.Request) -> httpx.Response:
        if "Kavinsky" in req.url.params["term"]:
            return httpx.Response(200, json={"results": {"songs": {"data": [{"id": "111"}]}}})
        return httpx.Response(200, json={"results": {}})

    c = httpx.Client(transport=httpx.MockTransport(handler))
    assert apple_music.resolve_songs([("Night Drive", "Kavinsky"), ("Nope", "Nobody")], client=c) == ["111", None]


def test_fixture_search_matches_prompt_words_and_always_returns_tracks():
    night = fixtures.search("late night drive through a neon city", limit=5)
    assert any("synthwave" in t["genres"] for t in night[:3])
    run = fixtures.search("high energy for a 5k run", limit=5)
    assert any("workout" in t["tags"] for t in run[:3])
    assert len(fixtures.search("zzzz nothing matches", limit=7)) == 7


def test_fixture_mode_serves_playlists_without_a_database(monkeypatch):
    monkeypatch.setattr("app.main.settings.use_fixtures", True)
    r = TestClient(app).post("/api/playlists", json={"prompt": "rainy sunday acoustic", "limit": 5})
    assert r.status_code == 200 and len(r.json()["tracks"]) == 5
    assert all(len(t["spotifyId"]) == 22 for t in r.json()["tracks"])


def test_daily_limit_per_ip_answers_429(client, monkeypatch):
    monkeypatch.setattr("app.main.playlist_limiter.per_ip", 2)
    codes = [client.post("/api/playlists", json={"prompt": "x"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    r = client.post("/api/playlists", json={"prompt": "x"})
    assert r.json()["detail"]["scope"] == "ip" and int(r.headers["retry-after"]) > 0


def test_proxy_secret_guards_api_but_not_health(client, monkeypatch):
    monkeypatch.setattr("app.main.settings.proxy_secret", "s3cret")
    assert client.post("/api/playlists", json={"prompt": "x"}).status_code == 403
    assert client.post("/api/playlists", json={"prompt": "x"}, headers={"X-Proxy-Secret": "nope"}).status_code == 403
    assert client.post("/api/playlists", json={"prompt": "x"}, headers={"X-Proxy-Secret": "s3cret"}).status_code == 200
    assert client.get("/health").status_code == 200


def test_limit_counts_the_forwarded_ip_only_behind_the_worker(client, monkeypatch):
    monkeypatch.setattr("app.main.playlist_limiter.per_ip", 1)
    # Without the proxy secret, X-Client-IP is ignored: a client cannot dodge the limit with it.
    assert client.post("/api/playlists", json={"prompt": "x"}, headers={"X-Client-IP": "1.1.1.1"}).status_code == 200
    assert client.post("/api/playlists", json={"prompt": "x"}, headers={"X-Client-IP": "2.2.2.2"}).status_code == 429
    monkeypatch.setattr("app.main.settings.proxy_secret", "s")
    for ip in ("1.1.1.1", "2.2.2.2"):
        r = client.post("/api/playlists", json={"prompt": "x"}, headers={"X-Proxy-Secret": "s", "X-Client-IP": ip})
        assert r.status_code == 200


def _log_in(monkeypatch, client, me: httpx.MockTransport | None = None):
    """Go through /login and /callback with Spotify's side faked; returns the callback response."""
    monkeypatch.setattr("app.main.settings.spotify_client_id", "id")
    monkeypatch.setattr("app.main.spotify.new_state", lambda: "st")
    monkeypatch.setattr("app.main.spotify.exchange_code", lambda code: {"access_token": "t", "expires_in": 3600})
    real = spotify.check_access
    me = me or httpx.MockTransport(lambda req: httpx.Response(200, json={"id": "u1"}))
    monkeypatch.setattr("app.main.spotify.check_access", lambda token: real(token, httpx.Client(transport=me)))
    client.get("/api/spotify/login", follow_redirects=False)  # stores the state in the session
    return client.get("/api/spotify/callback?code=c&state=st", follow_redirects=False)


@pytest.mark.parametrize(("me_status", "result"), [(200, "connected"), (403, "not_allowed"), (500, "error")])
def test_callback_checks_the_user_is_allowed(client, monkeypatch, me_status, result):
    r = _log_in(monkeypatch, client, httpx.MockTransport(lambda req: httpx.Response(me_status, json={"id": "u1"})))
    assert r.headers["location"].endswith(f"?spotify={result}")


def test_saving_as_a_user_spotify_refuses_answers_403(client, monkeypatch):
    def refuse(*args, **kwargs):
        raise spotify.NotAllowed("403")

    _log_in(monkeypatch, client)
    monkeypatch.setattr("app.main.spotify.create_playlist", refuse)
    r = client.post("/api/spotify/playlists", json={"name": "x", "track_ids": [TRACK_ID]})
    assert r.status_code == 403 and r.json()["detail"]["reason"] == "not_allowed"


def test_create_playlist_raises_not_allowed_on_403():
    c = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(403, json={})))
    with pytest.raises(spotify.NotAllowed):
        spotify.create_playlist("tok", "n", "d", ["t1"], client=c)


# ---- Shared demo account ----


@pytest.fixture
def shared(monkeypatch):
    """Shared save mode with Spotify faked: returns the list of requests Spotify got."""
    from app import main

    monkeypatch.setattr("app.main.settings.spotify_save_mode", "shared")
    monkeypatch.setattr("app.main.settings.spotify_shared_refresh_token", "refresh")
    monkeypatch.setattr(main, "_shared_account", None)
    main.shared_playlists.clear()
    main.shared_saves.reset()
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/api/token":
            return httpx.Response(200, json={"access_token": "acc", "expires_in": 3600})
        if req.url.path == "/v1/me":
            return httpx.Response(200, json={"id": "demo"})
        if req.url.path == "/v1/users/demo/playlists":
            return httpx.Response(201, json={"id": "p1", "external_urls": {"spotify": "https://open.spotify.com/playlist/p1"}})
        return httpx.Response(201, json={"snapshot_id": "s"})

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client
    monkeypatch.setattr("app.spotify.httpx.Client", lambda *a, **kw: real_client(transport=transport, **kw))
    return seen


def test_shared_mode_makes_a_public_neutral_playlist_without_login(client, shared):
    r = client.post("/api/spotify/playlists", json={"name": "my secret prompt", "track_ids": [TRACK_ID]})
    assert r.status_code == 200 and r.json() == {"url": "https://open.spotify.com/playlist/p1", "shared": True}
    import json

    body = json.loads(next(q for q in shared if q.url.path == "/v1/users/demo/playlists").content)
    assert body["public"] is True
    assert body["name"].startswith("Build your playlist #") and "secret" not in body["name"] + body["description"]
    assert spotify.SHARED_MARKER in body["description"]


def test_shared_mode_reuses_a_saved_track_list_and_caps_new_ones(client, shared, monkeypatch):
    from app import main

    monkeypatch.setattr(main.shared_saves, "per_ip", 2)
    other = ["0" * 22, "1" * 22, "2" * 22]
    for _ in range(3):  # the same list again costs nothing
        assert client.post("/api/spotify/playlists", json={"name": "x", "track_ids": [TRACK_ID]}).status_code == 200
    assert client.post("/api/spotify/playlists", json={"name": "x", "track_ids": [other[0]]}).status_code == 200
    r = client.post("/api/spotify/playlists", json={"name": "x", "track_ids": [other[1]]})
    assert r.status_code == 429 and r.json()["detail"]["scope"] == "ip"
    assert sum(q.url.path == "/v1/users/demo/playlists" for q in shared) == 2
    assert sum(q.url.path == "/api/token" for q in shared) == 1  # the access token is reused


def test_shared_mode_without_a_refresh_token_answers_503(client, shared, monkeypatch):
    monkeypatch.setattr("app.main.settings.spotify_shared_refresh_token", "")
    assert client.post("/api/spotify/playlists", json={"name": "x", "track_ids": [TRACK_ID]}).status_code == 503


def test_save_rejects_ids_that_are_not_spotify_ids(client):
    assert client.post("/api/spotify/playlists", json={"name": "x", "track_ids": ["abc"]}).status_code == 422


def test_shared_account_keeps_a_rotated_refresh_token():
    sent = []

    def handler(req):
        sent.append(req.content.decode())
        return httpx.Response(200, json={"access_token": "a", "expires_in": 0, "refresh_token": "new"})

    account = spotify.SharedAccount("old")
    account.token(httpx.Client(transport=httpx.MockTransport(handler)))
    # Expired at once (expires_in 0), so it refreshes again, now with the new token.
    account.token(httpx.Client(transport=httpx.MockTransport(handler)))
    assert "refresh_token=old" in sent[0] and "refresh_token=new" in sent[1]
