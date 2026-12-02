# syntax=docker/dockerfile:1

# ---- build: resolve dependencies and bake the embedding model into the image ----
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# Download the model now so a cold start does not have to fetch ~130 MB first.
# Keep the name in step with EMBEDDING_MODEL in app/config.py.
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ENV FASTEMBED_CACHE_PATH=/opt/models
RUN .venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding('${EMBEDDING_MODEL}')"

# ---- runtime ----
FROM python:3.12-slim
RUN useradd --system --create-home --uid 10001 app
WORKDIR /app

COPY --from=build /app/.venv /app/.venv
COPY --from=build /opt/models /opt/models
COPY app ./app

ENV PATH="/app/.venv/bin:$PATH" \
    FASTEMBED_CACHE_PATH=/opt/models \
    PYTHONUNBUFFERED=1 \
    PORT=8000
USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health')"

# Secrets and settings (DATABASE_URL, SPOTIFY_*, SESSION_SECRET, ...) come from the environment.
# --proxy-headers lets the app see the real scheme/host when it sits behind a proxy or the Cloudflare Worker.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]
