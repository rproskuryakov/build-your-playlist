"""Log in once as the shared demo account and print its refresh token.

Run from backend/: `uv run python -m scripts.spotify_shared_login`, with the backend stopped:
this script listens on the registered local redirect URI (SPOTIFY_REDIRECT_URI, by default
http://127.0.0.1:8000/api/spotify/callback) to catch Spotify's answer. Log in in the browser
as the dedicated demo account, not your own, then set the printed token as
SPOTIFY_SHARED_REFRESH_TOKEN wherever the backend runs, together with SPOTIFY_SAVE_MODE=shared.
"""

import http.server
import threading
import webbrowser
from urllib.parse import parse_qs, urlparse

from app import spotify
from app.config import settings


def main() -> None:
    if not settings.spotify_client_id or not settings.spotify_client_secret:
        raise SystemExit("Set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET first.")
    redirect = urlparse(settings.spotify_redirect_uri)
    if redirect.hostname not in ("127.0.0.1", "localhost"):
        raise SystemExit(f"SPOTIFY_REDIRECT_URI must be a local address for this script, not {redirect.geturl()}.")

    state = spotify.new_state()
    result: dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlparse(self.path)
            if url.path != redirect.path:
                self.send_error(404)
                return
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            ok = query.get("state") == state and "code" in query
            result.update(query if ok else {"error": query.get("error", "state mismatch")})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and go back to the terminal.")
            done.set()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer((redirect.hostname, redirect.port or 80), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = spotify.authorize_url(state, spotify.SHARED_SCOPES) + "&show_dialog=true"
    print("Log in as the shared demo account (show_dialog lets you switch accounts):\n" + url)
    webbrowser.open(url)
    done.wait()
    server.shutdown()

    if "code" not in result:
        raise SystemExit(f"Spotify login failed: {result.get('error')}")
    token = spotify.exchange_code(result["code"])
    spotify.check_access(token["access_token"])
    print("\nSPOTIFY_SHARED_REFRESH_TOKEN=" + token["refresh_token"])
    print("Keep it secret: it lets anyone edit the shared account's playlists.")


if __name__ == "__main__":
    main()
