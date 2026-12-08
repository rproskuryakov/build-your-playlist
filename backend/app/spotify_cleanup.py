"""Remove the shared demo account's old playlists, so it stays under Spotify's 10,000.

Run on a schedule (daily is plenty) where the backend's settings are:
`python -m app.spotify_cleanup` in the image, or `uv run python -m app.spotify_cleanup`.
Add `--dry-run` to list what would go.

Only playlists the app made are touched: owned by the account and with the
"Made with Build your playlist on <date>" description. One older than
SPOTIFY_SHARED_KEEP_DAYS goes only if nobody has saved it (0 followers), unless
`--include-followed` is given. Spotify has no real delete: the owner unfollowing a
playlist removes it from the account, and people who saved it may keep it.
"""

import argparse
import logging
import re
from datetime import date, timedelta

import httpx

from . import spotify
from .config import settings

log = logging.getLogger("spotify_cleanup")

DATE = re.compile(re.escape(spotify.SHARED_MARKER) + r"(\d{4}-\d{2}-\d{2})")


def made_on(description: str | None) -> date | None:
    """The date the app wrote into a shared playlist's description, if it made it."""
    m = DATE.search(description or "")
    try:
        return date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


def cleanup(
    token: str,
    keep_days: int,
    include_followed: bool = False,
    dry_run: bool = False,
    today: date | None = None,
    client: httpx.Client | None = None,
) -> list[str]:
    """Unfollow (remove) the shared account's expired playlists. Returns the removed ids."""
    cutoff = (today or date.today()) - timedelta(days=keep_days)
    with client or httpx.Client(timeout=15) as c:
        c.headers["Authorization"] = f"Bearer {token}"

        def call(method: str, url: str, **kw) -> dict:
            r = c.request(method, url, **kw)
            spotify._check(r, f"{method} {url}")
            return r.json() if r.content else {}

        me = call("GET", spotify.API + "/me")["id"]
        expired = []
        url: str | None = spotify.API + "/me/playlists?limit=50"
        while url:
            page = call("GET", url)
            for p in page["items"]:
                made = made_on(p.get("description"))
                if p["owner"]["id"] == me and made and made < cutoff:
                    expired.append(p)
            url = page.get("next")

        removed = []
        for p in expired:
            if not include_followed:
                followers = call("GET", f"{spotify.API}/playlists/{p['id']}", params={"fields": "followers.total"})
                if followers["followers"]["total"] > 0:
                    continue
            log.info("%s %s (%s)", "Would remove" if dry_run else "Removing", p["name"], p["id"])
            if not dry_run:
                call("DELETE", f"{spotify.API}/playlists/{p['id']}/followers")
            removed.append(p["id"])
    return removed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep-days", type=int, default=settings.spotify_shared_keep_days)
    parser.add_argument("--include-followed", action="store_true", help="also remove playlists people saved")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if not settings.spotify_shared_refresh_token:
        raise SystemExit("Set SPOTIFY_SHARED_REFRESH_TOKEN.")
    token = spotify.SharedAccount(settings.spotify_shared_refresh_token).token()
    removed = cleanup(token, args.keep_days, args.include_followed, args.dry_run)
    log.info("%s %d playlists.", "Would remove" if args.dry_run else "Removed", len(removed))


if __name__ == "__main__":
    main()
