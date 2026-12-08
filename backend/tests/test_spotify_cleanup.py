from datetime import date

import httpx

from app import spotify
from app.spotify_cleanup import cleanup, made_on

TODAY = date(2026, 12, 8)


def playlist(pid: str, owner: str, made: str | None) -> dict:
    desc = f"{spotify.SHARED_MARKER}{made}. Tap + to save it." if made else "my own mix"
    return {"id": pid, "name": pid, "owner": {"id": owner}, "description": desc}


def fake_spotify(playlists: list[dict], followers: dict[str, int]):
    deleted: list[str] = []
    pages = [playlists[:2], playlists[2:]]

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/v1/me":
            return httpx.Response(200, json={"id": "demo"})
        if path == "/v1/me/playlists":
            n = int(req.url.params.get("page", 0))
            nxt = f"{spotify.API}/me/playlists?page={n + 1}" if n + 1 < len(pages) else None
            return httpx.Response(200, json={"items": pages[n], "next": nxt})
        if req.method == "DELETE":
            deleted.append(path.split("/")[3])
            return httpx.Response(200)
        return httpx.Response(200, json={"followers": {"total": followers.get(path.split("/")[3], 0)}})

    return httpx.Client(transport=httpx.MockTransport(handler)), deleted


PLAYLISTS = [
    playlist("old", "demo", "2026-10-01"),
    playlist("fresh", "demo", "2026-12-01"),
    playlist("old_saved", "demo", "2026-09-01"),
    playlist("not_ours", "demo", None),
    playlist("someone_elses", "other", "2026-01-01"),
]


def test_cleanup_removes_only_old_unsaved_playlists_the_app_made():
    c, deleted = fake_spotify(PLAYLISTS, {"old_saved": 3})
    assert cleanup("tok", keep_days=30, today=TODAY, client=c) == ["old"]
    assert deleted == ["old"]


def test_cleanup_can_include_followed_and_dry_run():
    c, deleted = fake_spotify(PLAYLISTS, {"old_saved": 3})
    assert cleanup("tok", keep_days=30, include_followed=True, dry_run=True, today=TODAY, client=c) == ["old", "old_saved"]
    assert deleted == []


def test_made_on_reads_the_marker():
    assert made_on(spotify.shared_playlist_description(TODAY)) == TODAY
    assert made_on("Made with Build your playlist on 2026-13-40") is None
    assert made_on(None) is None
