# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# System deps for building wheels (psycopg, etc.)
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
  && rm -rf /var/lib/apt/lists/*

# uv is used only to export the locked dependency set; packages still install into
# the system interpreter with pip, so paths (alembic, uvicorn) are unchanged.
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv

# Install the exact versions from uv.lock (the set CI tests), not the newest versions
# that the pyproject ranges allow. Copied before the app code for layer caching.
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --no-dev --no-emit-project --no-hashes -o /tmp/requirements.txt \
 && pip install --no-cache-dir --upgrade pip \
 && pip install --no-cache-dir -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt

# Copy application files
COPY app ./app
COPY alembic.ini ./alembic.ini
COPY alembic ./alembic
COPY scripts ./scripts
COPY tests ./tests

# Install the project itself; dependencies are already satisfied from the lock.
RUN pip install --no-cache-dir --no-deps .

EXPOSE 8080

CMD ["/bin/bash", "-lc", "scripts/start.sh"]

