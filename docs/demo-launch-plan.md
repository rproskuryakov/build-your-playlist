# Demo launch plan

Written 2026-12-08, at commit `77be6aa`.

## Are we ready?

The code is ready for a demo. Hosting, configuration and abuse protection are not.

What works today, checked on 2026-12-08:

- Backend: 67 tests pass and `ruff check` is clean.
- Frontend: `npm run build` succeeds.
- Local catalog: 2.6 GB of Postgres. All 18,189 artists are described and embedded, so
  `SEMANTIC_SEARCH=true` can be on. On the eval set the judge's mean is 1.59 with it on
  and 1.36 with it off.
- The Cloudflare Worker, the backend Dockerfile, the `/api/health` endpoint and the Spotify
  and Apple Music save flows are all written.

What blocks a public link, besides deploying the database:

1. **Nothing has been deployed.** The backend image builds and works against the local
   catalog (done 2026-12-08), but the backend has no host, and `BACKEND_URL` in
   `wrangler.jsonc` is still a placeholder.
2. ~~Anyone can call `/api/playlists` as often as they like.~~ Done: rate limits in the
   Worker and the backend, a proxy secret, and a cache of parsed prompts (step 3).
3. **Spotify saving is limited to allowlisted users.** A Spotify app in Development Mode
   lets anyone log in, but its API refuses accounts that aren't on the dashboard's
   allowlist, and Spotify has cut that limit since 2025. Those users now get a clear
   message instead of an error code, but they still can't save.
4. **Production secrets are not set**: a real `SESSION_SECRET`, `SESSION_HTTPS_ONLY=true`,
   CORS and the redirect URI for the public domain.
5. **The demo has no non-commercial notice.** MSD, Last.fm tags and the Essentia models
   are licensed for non-commercial use only, and the catalog comes from everynoise. The
   page should say this is a non-commercial demo and credit the sources.

## Plan

### 1. Database (outside this plan, listed for its order)

- Use a managed Postgres with pgvector, with at least about 4 GB of storage: the database
  is 2.6 GB, and `tracks` is 2.1 GB of that.
- Restore it from a `pg_dump` of the local database. Running the ETL again is not needed.
- The backend reads only `tracks`, `track_genres`, `track_artists`, `artists`,
  `artist_links`, `artist_tags` and `track_features`. `track_tags`, `track_audio*` and
  `tag_names` can be left out of the dump to save space, but only if their materialized
  views will never be refreshed on the hosted copy.
- Give the backend a read-only role.

### 2. Backend

- [ ] Build the image on a machine where Docker works, or with the host's builder
      (Fly, Render or Cloud Run build from `backend/Dockerfile`):
      `docker build -t playlist-backend backend`.
- [ ] Deploy it in the same region as the database. Most of the request time goes to
      Gemini, but there are several database round trips per request.
- [ ] Set these environment variables:
  - `DATABASE_URL` (read-only role, `sslmode=require`)
  - `GEMINI_API_KEY`, on a paid tier: free-tier limits break during a demo
  - `SEMANTIC_SEARCH=true`, `USE_FIXTURES=false`
  - `SESSION_SECRET`: a new random value (`python -c "import secrets; print(secrets.token_urlsafe(48))"`)
  - `SESSION_HTTPS_ONLY=true`
  - `FRONTEND_URL`, `CORS_ORIGINS`, `SPOTIFY_REDIRECT_URI`: the Cloudflare domain
  - `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`
  - Optional: `APPLE_TEAM_ID`, `APPLE_KEY_ID`, `APPLE_PRIVATE_KEY`
- [ ] Keep at least one instance running (`min_instances=1`, or an equivalent). A cold
      start, followed by opening the database pool, makes the first playlist slow.
- [ ] Check `GET /health` on the backend URL.

### 3. Abuse and cost protection

Built and tested end to end through `wrangler dev`:

- [x] Worker: 6 requests a minute per IP on `POST /api/playlists` (the `PLAYLIST_LIMITER`
      binding).
- [x] Backend: 100 a day per IP and 3,000 a day in total (`PLAYLISTS_PER_IP_PER_DAY`,
      `PLAYLISTS_PER_DAY`), counted in memory.
- [x] The backend accepts `/api/*` only with the Worker's `X-Proxy-Secret`, and trusts the
      Worker's `X-Client-IP` only then.
- [x] Parsed prompts are cached, so repeated prompts skip Gemini.
- [x] The frontend shows the limit messages.
- [ ] Generate one secret and set it in both places: `npx wrangler secret put PROXY_SECRET`
      and the backend's `PROXY_SECRET`.
- [ ] Set a monthly budget alert, or a spending cap, on the Gemini project.
- [ ] Lower the `limit` ceiling in `PlaylistRequest` from 100 to the value the UI uses (30).

### 4. Frontend and Worker

- [ ] Set `BACKEND_URL` in `wrangler.jsonc` (or as a Worker variable).
- [ ] Add a footer: a non-commercial demo, with credits for the Million Song Dataset,
      Last.fm, Essentia (MTG-UPF), everynoise.com and Spotify. Say that prompts are sent
      to Google Gemini.
- [ ] `npx wrangler login`, then `npm run deploy`. Add a custom domain if there is one.

### 5. Spotify and Apple Music

- [ ] In the Spotify dashboard, register `https://<domain>/api/spotify/callback`.
- [x] Development Mode: built `SPOTIFY_SAVE_MODE=shared`, which saves into one dedicated
      demo account, plus Export ("Copy Spotify links", "Download CSV") as a fallback.
- [ ] Create the dedicated Spotify account. Development Mode requires the app owner to have
      Premium, so keep the app on your own Premium account and add the free demo account
      to the allowlist (User Management). If Spotify refuses it, the login script stops at
      `GET /me`; the demo account then needs Premium too. Run
      `uv run python -m scripts.spotify_shared_login` with the backend stopped. Set
      `SPOTIFY_SAVE_MODE=shared` and `SPOTIFY_SHARED_REFRESH_TOKEN` on the backend.
- [ ] Schedule `python -m app.spotify_cleanup` daily (the host's cron, or a scheduled job
      running the same image). Run it once with `--dry-run` first.
- Earlier options, kept for reference:
  - (a) Allowlist the demo's audience by email (fine for a known group of reviewers).
  - (b) Apply for extended quota (this takes time and may be refused for a demo).
  - (c) Leave it as it is: users who aren't on the allowlist go through the login, then see
        "Saving to Spotify is open to invited accounts…" and keep the per-track links.
        This is built.
- [ ] Apple Music needs a paid Apple Developer membership and a MusicKit key. Without
      them, hide the button: the backend answers 503.

### 6. Smoke test on the deployed site

- [ ] `GET https://<domain>/api/health` returns `{"status":"ok"}`.
- [ ] Five prompts of different kinds (genre, mood, activity, "like <artist>", tempo)
      each return about 30 tracks in under about 5 s.
- [ ] Previews play. `preview_url` points to old Spotify CDN URLs from the everynoise
      captures, and they could stop working at any time (see `audio-features.md`).
- [ ] Save to Spotify: a public "Build your playlist #…" playlist appears in the demo
      account, and a different Spotify account can save it with "+". Saving the same
      playlist again returns the same link.
- [ ] "Copy Spotify links", pasted into a playlist in the Spotify desktop app, adds the
      tracks. "Download CSV" downloads a file.
- [ ] Hit the rate limit on purpose and check the friendly message.
- [ ] Call the backend URL directly, without the Worker header: it should be rejected.
- [ ] Mobile layout.

### 7. Observability (enough for a demo)

- [ ] An uptime check on `/api/health`, through the Worker.
- [ ] Error tracking in the backend (Sentry or similar), or at least access logs kept by
      the host.
- [ ] Log each prompt's latency and whether Gemini failed and full-text search filled the
      playlist, so weak results can be found later. Do not log IP addresses together with
      prompts.

### 8. Launch day

1. Deploy the database, then the backend, then check `/health`.
2. Deploy the Worker and the site, then run the smoke test (step 6).
3. Share the link with a small group first, and watch Gemini usage and errors for a day.
4. Then share it widely.

Rollback: `wrangler rollback` for the site. Redeploy the previous image tag for the
backend. The database is read-only, so it needs no rollback.

## Known limitations to state in the demo

- The catalog is about 18k artists and 2.1M tracks, from everynoise captures up to 2023.
  It has no newer releases and no track popularity.
- Tempo is known for about 11% of tracks, so tempo prompts re-rank results rather than
  filter them.
- Weak results for mood and activity prompts are the most likely complaint (judge mean 1.59 of 2).
