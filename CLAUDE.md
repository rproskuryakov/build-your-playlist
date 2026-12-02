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
- `uv run scrapy crawl genres -O out.json`: parse the everynoise.com genre map. `ROBOTS_TXT_OBEY` is on, and the Postgres pipeline is a stub that is not yet enabled in settings.
- everynoise.com currently answers Scrapy's default user agent with a Cloudflare 403, so the spider yields nothing until that is resolved. Do not work around it by spoofing a browser UA. The site's robots.txt carries `Content-Signal: ai-train=no, use=reference` and blocks many AI crawlers.

## Project

A small website that builds a music playlist from a natural-language (AI) prompt.

## Planned architecture

- **Frontend**: TypeScript, React and Astro (React used as islands inside Astro pages).
- **Backend**: FastAPI (Python). It takes the user's prompt, uses an AI model to turn it into genre and metadata criteria, queries Postgres, and returns a playlist.
- **Scraper**: Scrapy (Python) spiders that parse genre and artist metadata from everynoise.com and load it into Postgres.
- **Database**: Postgres. It is the shared contract between the scraper (writer) and the backend (reader), so schema changes must be coordinated across both.

## Conventions to establish

Add the following once they exist: directory layout (frontend, backend and scraper as separate packages), Python dependency and env tooling, the migration tool, how to run each service locally, and how to run a single test.
