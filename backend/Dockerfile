# syntax=docker/dockerfile:1

# ---- build: resolve dependencies ----
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
# --build-arg UV_GROUPS="--group rerank" adds torch for track reranking (TRACK_RERANK);
# mount the exported text tower and point TTMR_TEXT_DIR at it.
ARG UV_GROUPS=""
RUN uv sync --frozen --no-dev --no-install-project $UV_GROUPS

# ---- runtime ----
FROM python:3.12-slim
RUN useradd --system --create-home --uid 10001 app
WORKDIR /app

COPY --from=build /app/.venv /app/.venv
COPY app ./app

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PORT=8000
USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health')"

# Secrets and settings (DATABASE_URL, SPOTIFY_*, SESSION_SECRET, ...) come from the environment.
# --proxy-headers lets the app see the real scheme/host when it sits behind a proxy or the Cloudflare Worker.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
