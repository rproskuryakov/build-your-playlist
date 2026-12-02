# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Status

`frontend/`, `backend/` and `scraper/` are scaffolded. The database schema is not, and `POST /api/playlists` is a stub that returns no tracks.

## Commands

Backend (`backend/`, managed with uv):
- `uv sync`: install dependencies
- `uv run fastapi dev app/main.py` (or `uv run uvicorn app.main:app --reload`): run the API on :8000
- `uv run pytest`, or `uv run pytest tests/test_api.py::test_health` for a single test
- `uv run ruff check .`

Frontend (`frontend/`):
- `npm install`, `npm run dev` (:4321), `npm run build`
- Requires Node >=22.23.4 (Astro 7 refuses to run on older versions).
- The React integration was added by hand in `astro.config.mjs`, so `astro add` is not needed.

Scraper (`scraper/`, Scrapy + uv):
- `uv run scrapy crawl genres -O out.json`: parse the everynoise.com genre map. `ROBOTS_TXT_OBEY` is on, and scraped genres are upserted into MongoDB (`scraper.genres`) by `MongoPipeline`.
- Pages that error are recorded in MongoDB (`scraper.failed_pages`, via `everynoise/failed_pages.py`) and retried with `uv run scrapy crawl genres -a retry_failed=1`. Start it with `docker compose up mongo`. `uv run pytest` runs the tests.
- everynoise.com currently answers Scrapy's default user agent with a Cloudflare 403, so the spider yields nothing until that is resolved. Do not work around it by spoofing a browser UA. The site's robots.txt carries `Content-Signal: ai-train=no, use=reference` and blocks many AI crawlers.

ETL (`etl/`, uv): `uv run python -m etl_genres.sync` upserts `scraper.genres` from MongoDB into the Postgres `genres` table. `uv run pytest` runs the tests, which cover only the mapping and the SQL text, not a live Postgres.

## Project

A small website that builds a music playlist from a natural-language (AI) prompt.

## Planned architecture

- **Frontend**: TypeScript, React and Astro (React used as islands inside Astro pages).
- **Backend**: FastAPI (Python). It takes the user's prompt, uses an AI model to turn it into genre and metadata criteria, queries the genre data, and returns a playlist.
- **Scraper**: Scrapy (Python) spiders that parse genre and artist metadata from everynoise.com and store it in MongoDB.
- **Scraper storage**: all scraper output goes to MongoDB: scraped genres and the retry queue of failed pages.
- **Database**: Postgres, with an initial `genres` table in `db/migrations`. The backend reads only from Postgres. The scraper never writes to it: the separate `etl/` process copies genres from MongoDB (`scraper.genres`) into Postgres, so MongoDB document fields and the Postgres columns must be kept in step.

## Conventions to establish

Add the following once they exist: directory layout (frontend, backend and scraper as separate packages), Python dependency and env tooling, the migration tool, how to run each service locally, and how to run a single test.
