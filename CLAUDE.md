# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Status

`frontend/`, `backend/` and `scraper/` are scaffolded. A local Postgres can be filled with tracks from R2 (see ETL below).

## Commands

Backend (`backend/`, managed with uv):
- `uv sync`: install dependencies
- `uv run fastapi dev app/main.py` (or `uv run uvicorn app.main:app --reload`): run the API on :8000
- `uv run pytest`, or `uv run pytest tests/test_api.py::test_health` for a single test
- `uv run ruff check .`
- `USE_FIXTURES=true` (set in `backend/.env`, gitignored) serves `/api/playlists` from `app/fixtures_data.json` (30 real Spotify tracks) with no Postgres or embedding model. Regenerate it with `uv run python -m scripts.build_fixtures`.
- Run everything on `127.0.0.1`, not `localhost`: Spotify rejects `localhost` redirect URIs, and the session cookie must stay on one host. Register `http://127.0.0.1:8000/api/spotify/callback` in the Spotify dashboard, and start the frontend with `npm run dev -- --host 127.0.0.1`.
- `uv run python -m app.index_artists`: Gemini (`GEMINI_MODEL`) describes each artist in `artists` (mood, energy, instruments, vocals, tempo, production, era, listening contexts) from its profile facts, then the descriptions are embedded. About 18.2k artists; 9.8k new ones took about 12 minutes. It resumes, and redescribes artists whose description came from another model or `DESCRIPTION_VERSION`.
- `uv run python -m app.evaluate`: run the 42 prompts in `eval/prompts.toml` with `SEMANTIC_SEARCH` off and on, and score each playlist: genre fit, expected-artist recall, avoided genres, distinct artists, and a Gemini judge's 0–2 rating of each artist (from name, genres and titles, not the generated description). Parsed prompts and ratings are cached in `eval/criteria_cache.json` and `eval/judgments.json` (committed) and random tie-breaks are seeded, so reruns are repeatable and take under a minute. `--check` lists prompt names missing from the catalog; `--out run.json` saves the playlists. For mood and activity prompts the judge is the better measure: genre lists are a weak proxy there.
- Settings come from `backend/.env` or the repo-root `.env` (`SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, `SESSION_SECRET`, `DATABASE_URL`; see `app/config.py`).

- `docker build -t playlist-backend backend`, then run with the settings as environment variables (`DATABASE_URL`, `SPOTIFY_*`, `SESSION_SECRET`, and so on). The image listens on `$PORT` (default 8000) and has a `/health` check. It has not been built on this machine, because Docker hangs here.

Frontend (`frontend/`):
- `npm install`, `npm run dev` (:4321), `npm run build`
- Requires Node >=22.23.4 (Astro 7 refuses to run on older versions).
- The React integration was added by hand in `astro.config.mjs`, so `astro add` is not needed.

Cloudflare (`frontend/`): the static Astro build is served by Cloudflare static assets, and `worker/index.ts` forwards `/api/*` to the FastAPI backend (`BACKEND_URL` in `wrangler.jsonc`), so the Spotify session cookie stays first-party. Production builds call the same origin (`API_URL` is empty when `import.meta.env.PROD`).
- `npm run cf:dev`: build, then run the Worker locally on :8787 (reads `.dev.vars`, copy `.dev.vars.example`)
- `npm run deploy`: build and deploy (needs `npx wrangler login`)
- After deploying, set the backend's `FRONTEND_URL`, `CORS_ORIGINS`, `SPOTIFY_REDIRECT_URI` and `SESSION_HTTPS_ONLY` to the Cloudflare domain (see `backend/.env.example`), and register that redirect URI in the Spotify dashboard.

Scraper (`scraper/`, Scrapy + uv):
- `uv run scrapy crawl genres -O out.json`: parse the everynoise.com genre map. `ROBOTS_TXT_OBEY` is on, and scraped genres are upserted into MongoDB (`scraper.genres`) by `MongoPipeline`.
- Pages that error are recorded in MongoDB (`scraper.failed_pages`, via `everynoise/failed_pages.py`) and retried with `uv run scrapy crawl genres -a retry_failed=1`. Start it with `docker compose up mongo`. `uv run pytest` runs the tests.
- Scrapy 2.20 calls only `async def start()`; a spider with just `start_requests()` crawls nothing.
- `uv run scrapy crawl wayback_download` copies everynoise pages from the Wayback Machine into R2 (`R2_*` in the repo-root `.env`, loaded by `settings.py`), gzipped under `everynoise/wayback/`. It reads the CDX index first and saves it to `index/<kind>/` (`-a index_only=1` stops there); later runs reuse that index and skip stored pages. Genre pages use their newest capture. Artist profiles (`artistprofile.cgi?id=`) use their newest capture up to 2023, since from 2024 the page loaded its discography in the browser and captures hold no tracks. `everynoise/parsing.py` parses both kinds.
- `uv run python -m everynoise.priority` ranks artists by how many stored genre pages list them and saves the ranking to R2; `wayback_download -a what=artists -a order=priority -a limit=N` then downloads the top N profiles first. Newer genre pages link profiles as `artistprofile.html?id=`, older ones as `artistprofile.cgi?id=`.
- `uv run python -m everynoise.export_profiles` parses every stored artist profile into `everynoise/parsed/artist_profiles.jsonl.gz` in R2: one artist per line, with genres, releases and their tracks, "fans also like" and the capture `snapshot`. It rebuilds the whole file on each run.
- The live everynoise.com answers even a browser user agent with a Cloudflare 403 now.
- everynoise.com answers Scrapy's default user agent with a Cloudflare 403, so `USER_AGENT` in `settings.py` is a browser-like string. The data is used for playlist lookup only, not for AI training (the site's `robots.txt` carries `ai-train=no`).

ETL (`etl/`, uv): `uv run python -m etl_genres.sync` upserts `scraper.genres` from MongoDB into the Postgres `genres` table. `uv run python -m etl_tracks.load` downloads `everynoise/parsed/artist_profiles.jsonl.gz` from R2 (or reads `--file <path>`) and upserts it into `tracks` (about 2.1M rows from 18.4k profiles, about 6 minutes): each artist's own tracks with the artist's genres, one per song title, skipping `appears_on` releases. It also upserts each artist with tracks into `artists` (migration 0006) with the profile facts that ground its description (genres, release years and titles, "fans also like"); changed facts clear the description and its embedding. `uv run pytest` runs the tests, which cover only the mapping and the SQL text, not a live Postgres.

`uv run python -m etl_msd.load --data-dir <dir>` (migration 0009) matches catalog tracks to the Million Song Dataset by normalized artist and title (`etl_msd/keys.py`) and replaces `track_features` (tempo, key, mode, loudness, time signature, duration, year), `track_tags` (Last.fm tags) and `artist_links` (Last.fm similar tracks rolled up to artists), then refreshes `artist_tags` and `tag_names`. The data is for non-commercial use only. It takes the files from `<dir>`, else from R2 (`msd/`), else from millionsongdataset.com (HTTP only, a few hundred KB a second), uploading what it downloads to R2; `--upload-only` copies files on disk to R2. MSD's Echo Nest `artist_similarity.db` is no longer downloadable (403), so it is used only if placed in R2 at `msd/artist_similarity.db`.

`uv run --group audio python -m etl_essentia.load` (migration 0008) tags `--per-artist` (4) tracks per artist, most-followed artists first, from their 30-second Deezer previews with Essentia models: mood, danceability, voice, timbre and other probabilities, DEAM valence/arousal, top Discogs styles, MTG-Jamendo moods and instruments, and the mean Discogs-EffNet embedding (`track_audio`, `track_audio_labels`), averaged per artist in the `artist_audio` and `artist_audio_labels` views. Every attempt is recorded, so reruns resume; `--limit-artists N` for a small run, `--refresh-only` to refresh the views. About 1.5 s per track on an M1 Pro. Previews are deleted after tagging. Models are downloaded to `~/.cache/essentia-models` and are CC BY-NC-SA (non-commercial). `essentia-tensorflow` only has Python 3.14 wheels, so `etl/` is pinned to 3.14; the `audio` group is not installed by default. Deezer's API needs no key and allows 50 requests per 5 seconds; lookups are paced to 9 a second (`--requests-per-second`) whatever `--workers` (16) is. Deezer returns only tracks licensed in the caller's country (by IP): from Georgia, Green Day and Linkin Park return almost nothing. A field query (`artist:"…" track:"…"`) misses many songs a plain query finds, so the plain query is the fallback. Remixes, live versions, skits and the like (`VARIANT_WORDS`) are tried only after studio titles. A 20-artist trial tagged 74 tracks in 81 s, 4 tracks for 18 of the 20 artists; tagging, which already uses every core, caps a run at about 1 track a second.

Local data: `docker compose up -d db` (pulling the image is slow here; migrations run only on an empty volume, so apply a new one by hand with `docker compose exec -T db psql -U postgres -d playlist < db/migrations/<file>.sql`), then `etl_tracks.load`, then `uv run python -m app.index_artists` in `backend/` for semantic search. Gemini's embedding quota counts each text (3000 a minute on Tier 1, 100 on the free tier); embedding requests are paced to `GEMINI_EMBEDDING_TEXTS_PER_MINUTE` (2900), and 429s, 5xx and dropped connections are retried. Tracks have no vectors of their own (migration 0007 dropped them): embedding 1.17M tracks took hours, and their text (title, artist, genres) said little a model could use.

## Project

A small website that builds a music playlist from a natural-language (AI) prompt.

## Planned architecture

- **Frontend**: TypeScript, React and Astro (React used as islands inside Astro pages).
- **Backend**: FastAPI (Python). It takes the user's prompt, uses an AI model to turn it into genre and metadata criteria, queries the genre data, and returns a playlist.
- **Scraper**: Scrapy (Python) spiders that parse genre and artist metadata from everynoise.com and store it in MongoDB.
- **Scraper storage**: all scraper output goes to MongoDB: scraped genres and the retry queue of failed pages.
- **Search** (`backend/app/search.py`): `POST /api/playlists` first asks Gemini (`app/prompt_parser.py`, `GEMINI_API_KEY`, `GEMINI_MODEL`, structured JSON output) for genres, artists and moods. `app/matching.py` maps them to catalog names (the `track_genres` and `track_artists` materialized views, migrations 0003 and 0004, which `etl_tracks.load` refreshes). `search_by_criteria` then scores artists by weighted genre overlap, plus a bonus for named artists, and samples up to 2 tracks per top artist. With `SEMANTIC_SEARCH=true` (`search_by_artists`), artists are also ranked by the cosine distance between the prompt (plus its parsed moods) and their description embedding (`artists.embedding`, from `app.index_artists`); that distance breaks ties among equal genre scores, and the two rankings are fused by reciprocal rank fusion, so artists that fit the sound join even when no genre matched. When Gemini fails (one retry on 429/503), or too few tracks are found, full-text search on the raw prompt fills the playlist. Embeddings come from Gemini (`app/embeddings.py`, `GEMINI_EMBEDDING_MODEL`, `gemini-embedding-2` at 384 dims). That model takes the task as a text prefix, not a parameter: prompts are embedded as `task: search result | query: ...` and artist descriptions as `title: none | text: ...`, without the artist's name, since words in names matched prompts about sound. The dimension is fixed in `db/migrations/0006_artists.sql` (`vector(384)`); changing the model or the dimension means re-embedding every artist.
- **Spotify** (`backend/app/spotify.py`): creating a playlist needs the user's login (Authorization Code flow), because the app's client credentials cannot write to a user's account. The token lives in the signed session cookie. The flow is `GET /api/spotify/login`, then `/callback`, then `POST /api/spotify/playlists`, which answers 401 with a `login_url` when there is no valid token.
- **Save buttons** (`frontend/src/components/SaveButtons.tsx`): "Save to Spotify" calls the backend, and on a 401 it stashes the playlist in `sessionStorage`, sends the user through Spotify login, and finishes saving when they return with `?spotify=connected`. "Save to Apple Music" runs in the browser: MusicKit JS signs the user in, the backend (`app/apple_music.py`) supplies the developer token and matches tracks to catalog song ids by artist and title, and the playlist is created in the user's library. It needs `APPLE_TEAM_ID`, `APPLE_KEY_ID` and `APPLE_PRIVATE_KEY`.
- **Tracks table**: `tracks` (migration 0002) is searched by the backend and filled by `etl/etl_tracks` from the everynoise artist profiles. `popularity` is left NULL: the profiles carry artist follower counts, not track popularity.
- **Database**: Postgres with pgvector (the `pgvector/pgvector` image in `docker-compose.yml`), with an initial `genres` table in `db/migrations`. The backend reads only from Postgres. The scraper never writes to it: the separate `etl/` process copies genres from MongoDB (`scraper.genres`) into Postgres, so MongoDB document fields and the Postgres columns must be kept in step.

## Conventions to establish

Add the following once they exist: directory layout (frontend, backend and scraper as separate packages), Python dependency and env tooling, the migration tool, how to run each service locally, and how to run a single test.
