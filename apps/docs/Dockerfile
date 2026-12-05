# syntax=docker/dockerfile:1

# ==============================================================================
# Stage 0: Exact Node.js runtime for TypeDoc
# ==============================================================================
FROM node:26.14.0-trixie-slim AS node-runtime

# ==============================================================================
# Stage 1: Build environment
# ==============================================================================
FROM python:3.15.2-slim-trixie AS builder

WORKDIR /build

# Copy the Node.js runtime into the matching Debian-based Python builder image.
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN printf '%s\n' '#!/bin/sh' 'exec node /usr/local/lib/node_modules/npm/bin/npm-cli.js "$@"' > /usr/local/bin/npm \
    && printf '%s\n' '#!/bin/sh' 'exec node /usr/local/lib/node_modules/npm/bin/npx-cli.js "$@"' > /usr/local/bin/npx \
    && chmod +x /usr/local/bin/npm /usr/local/bin/npx

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    git \
    libatomic1 \
    && rm -rf /var/lib/apt/lists/*

# Install uv
COPY --from=ghcr.io/astral-sh/uv:0.13.6 /uv /usr/local/bin/uv

# Copy documentation source
COPY .python-version /build/.python-version
COPY apps/docs/ /build/apps/docs/
COPY services/core-api/ /build/services/core-api/
COPY apps/web/ /build/apps/web/
COPY packages/ /build/packages/

WORKDIR /build/apps/docs

# Install Python dependencies
RUN uv sync --locked

# Install TypeDoc and the frontend dependencies its TypeScript config resolves.
RUN npm ci

WORKDIR /build/apps/web
RUN npm ci

# Generate OpenAPI (requires core-api dependencies)
WORKDIR /build/services/core-api
RUN uv sync --locked

WORKDIR /build/apps/docs

# Run build script (generates OpenAPI, TypeDoc, and builds MkDocs)
RUN node --version && uv run --no-sync python --version && bash scripts/build.sh

# ==============================================================================
# Stage 2: Runtime (nginx)
# ==============================================================================
FROM nginx:1.28-alpine AS runtime

# Copy built documentation
COPY --from=builder /build/apps/docs/site /usr/share/nginx/html

# Copy nginx configuration
COPY apps/docs/nginx.conf /etc/nginx/conf.d/default.conf

# Expose port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget --no-verbose --tries=1 --spider http://localhost:8080/health || exit 1

CMD ["nginx", "-g", "daemon off;"]
