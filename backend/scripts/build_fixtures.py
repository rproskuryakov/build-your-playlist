"""Look up real Spotify ids for a curated track list and write app/fixtures_data.json.

Run from backend/: `uv run python scripts/build_fixtures.py`. Needs SPOTIFY_CLIENT_ID and
SPOTIFY_CLIENT_SECRET (client-credentials flow; reads only public catalog data).
"""

import base64
import json
from pathlib import Path

import httpx

from app.config import settings

# (title, artist, genres, mood/situation tags used by the fixture search)
CURATED = [
    ("Nightcall", "Kavinsky", ["synthwave", "electro house"], "night drive neon city late dark"),
    ("A Real Hero", "College", ["synthwave"], "night drive neon city retro"),
    ("Resonance", "HOME", ["chillwave", "synthwave"], "night drive calm dreamy late"),
    ("Sunset", "The Midnight", ["synthwave"], "night drive neon city evening"),
    ("Tech Noir", "Gunship", ["dark synthwave"], "night drive neon city dark"),
    ("Blinding Lights", "The Weeknd", ["synth-pop"], "night drive city late"),
    ("Holocene", "Bon Iver", ["indie folk"], "rainy sunday slow acoustic morning calm"),
    ("Skinny Love", "Bon Iver", ["indie folk"], "rainy sunday slow acoustic sad"),
    ("The Night We Met", "Lord Huron", ["indie folk"], "rainy slow acoustic sad evening"),
    ("Fast Car", "Tracy Chapman", ["folk"], "acoustic slow morning classic"),
    ("River", "Joni Mitchell", ["folk"], "rainy sunday acoustic winter sad"),
    ("Hallelujah", "Jeff Buckley", ["singer-songwriter"], "rainy slow acoustic sad"),
    ("Mad World", "Gary Jules", ["alternative"], "rainy slow sad piano"),
    ("Gymnopédie No. 1", "Erik Satie", ["classical", "piano"], "rainy sunday calm focus morning slow"),
    ("Weightless", "Marconi Union", ["ambient"], "focus calm sleep study relax slow"),
    ("Eye of the Tiger", "Survivor", ["rock"], "workout run energy gym motivation"),
    ("Lose Yourself", "Eminem", ["hip hop"], "workout run energy gym motivation"),
    ("Till I Collapse", "Eminem", ["hip hop"], "workout run energy gym motivation"),
    ("Stronger", "Kanye West", ["hip hop"], "workout run energy gym motivation"),
    ("Can't Hold Us", "Macklemore & Ryan Lewis", ["hip hop"], "workout run energy fast"),
    ("Titanium", "David Guetta", ["edm"], "workout run energy party"),
    ("Harder, Better, Faster, Stronger", "Daft Punk", ["electronic"], "workout run energy fast"),
    ("Sandstorm", "Darude", ["trance"], "workout run energy fast party"),
    ("Don't Stop Me Now", "Queen", ["rock"], "workout run energy happy party classic"),
    ("Bohemian Rhapsody", "Queen", ["rock"], "classic epic singalong"),
    ("Mr. Brightside", "The Killers", ["indie rock"], "party singalong night energy"),
    ("Smells Like Teen Spirit", "Nirvana", ["grunge"], "energy angry classic rock"),
    ("Billie Jean", "Michael Jackson", ["pop"], "classic dance party"),
    ("Take Five", "The Dave Brubeck Quartet", ["jazz"], "jazz calm evening focus classic"),
    ("So What", "Miles Davis", ["jazz"], "jazz calm night focus classic"),
]


def main() -> None:
    basic = base64.b64encode(f"{settings.spotify_client_id}:{settings.spotify_client_secret}".encode()).decode()
    with httpx.Client(timeout=15) as c:
        r = c.post(
            "https://accounts.spotify.com/api/token",
            headers={"Authorization": f"Basic {basic}"},
            data={"grant_type": "client_credentials"},
        )
        r.raise_for_status()
        c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"

        out, missed = [], []
        for title, artist, genres, tags in CURATED:
            q = f'track:"{title}" artist:"{artist.split(" & ")[0]}"'
            res = c.get("https://api.spotify.com/v1/search", params={"q": q, "type": "track", "limit": 1})
            res.raise_for_status()
            items = res.json()["tracks"]["items"]
            if not items:
                missed.append(f"{artist} - {title}")
                continue
            t = items[0]
            out.append(
                {
                    "spotify_id": t["id"],
                    "title": t["name"],
                    "artist": t["artists"][0]["name"],
                    "genres": genres,
                    "preview_url": t.get("preview_url"),
                    "tags": tags,
                }
            )
    path = Path(__file__).resolve().parents[1] / "app" / "fixtures_data.json"
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(out)} tracks to {path.name}; not found: {missed or 'none'}")


if __name__ == "__main__":
    main()
