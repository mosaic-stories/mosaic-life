# Mosaic Life - Local Development & ECS Operations
#
# Production and staging deployments are handled by CI (.github/workflows/build-push.yml
# `deploy-ecs`, cdk-deploy.yml); see infra/DEPLOYMENT.md. This justfile covers what CI
# doesn't: local development, validation, and ECS inspection/debugging.
#
# The former EKS/ArgoCD recipes were removed with the cluster; the dormant return path is
# documented in infra/EKS-RETURN.md.

AWS_REGION := env_var_or_default("AWS_REGION", "us-east-1")
AWS_ACCOUNT := "033691785857"
COMPOSE := "docker compose -f infra/compose/docker-compose.yml"

# Default recipe - show available commands
default:
    @echo "Mosaic Life"
    @echo ""
    @echo "Local dev:    just start | stop | dev | dev-backend | dev-logs [service]"
    @echo "Validation:   just validate-backend | validate-frontend | validate-all"
    @echo "ECS:          just ecs-status [env] | ecs-logs [env] [svc] | ecs-exec [env]"
    @echo "Staging:      just staging-up | staging-down"
    @echo ""
    @just --list

# ============================================================
# Local Development (Docker Compose)
# ============================================================

# Start the full local stack
start:
    {{COMPOSE}} up -d
    @echo ""
    @echo "✓ Docker Compose stack started"
    @echo "  - Web App:     http://localhost:5173"
    @echo "  - API:         http://localhost:8080 (docs at /docs)"
    @echo "  - PostgreSQL:  localhost:25432"
    @echo ""
    @echo "Logs: just dev-logs [service]   Stop: just stop"

# Stop the local stack (containers preserved)
stop:
    {{COMPOSE}} stop
    @echo "✓ Docker Compose stack stopped"

# Tear down the local stack (removes containers)
down:
    {{COMPOSE}} down

# Restart the local stack
restart:
    {{COMPOSE}} restart
    @echo "✓ Docker Compose stack restarted"

# Rebuild local stack from scratch (no cache)
rebuild-docker:
    {{COMPOSE}} down
    docker volume rm compose_web-node-modules
    {{COMPOSE}} build --no-cache
    {{COMPOSE}} up -d

# Tail local service logs
dev-logs service="":
    {{COMPOSE}} logs -f {{service}}

# Start backend services only (for use with Vite dev server)
dev-backend:
    {{COMPOSE}} up -d core-api postgres
    @echo ""
    @echo "✓ Backend services started"
    @echo "  - API:         http://localhost:8080 (docs at /docs)"
    @echo "  - PostgreSQL:  localhost:25432"
    @echo ""
    @echo "Run the frontend with: just dev"

# Run Vite dev server for frontend development (with hot reload)
dev:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Starting Vite dev server..."
    echo "Make sure backend is running: just dev-backend"
    cd apps/web
    npm install
    npm run dev

# ============================================================
# Code Quality & Validation
# ============================================================

# Run ruff linting on backend code (checks app/ and tests/ to match CI)
lint-backend:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Running ruff linting on services/core-api..."
    cd services/core-api
    uv run ruff check .
    echo "✓ Ruff linting passed"

# Check ruff formatting on backend code (checks app/ and tests/ to match CI)
format-backend:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Checking ruff formatting on services/core-api..."
    cd services/core-api
    uv run ruff format --check .
    echo "✓ Ruff formatting check passed"

# Regenerate contracts/world-v1.openapi.json from the World API routes
world-openapi:
    cd services/core-api && uv run python ../../scripts/generate_world_openapi.py

# Regenerate the SDK types (apps/web/src/sdk/world/schema.d.ts) from the contract
world-sdk:
    cd apps/web && npm run sdk:generate

# Run mypy type checking on backend code
typecheck-backend:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Running mypy type checking on services/core-api..."
    cd services/core-api
    uv run mypy app/
    echo "✓ MyPy type checking passed"

# Run all backend validation (ruff lint + format + mypy)
validate-backend: lint-backend format-backend typecheck-backend
    @echo ""
    @echo "✓ All backend validation checks passed!"

# Run ruff linting with auto-fix and formatting (fixes app/ and tests/ to match CI)
lint-fix-backend:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Running ruff with auto-fix and formatting on services/core-api..."
    cd services/core-api
    uv run ruff check --fix .
    uv run ruff format .
    echo "✓ Ruff auto-fix and formatting completed"

# Run frontend linting
lint-frontend:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Running ESLint on apps/web..."
    cd apps/web
    npm run lint
    echo "✓ ESLint passed"

# Run frontend type checking
typecheck-frontend:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "Running TypeScript type checking on apps/web..."
    cd apps/web
    npx tsc --noEmit
    echo "✓ TypeScript type checking passed"

# Run all frontend validation (lint + typecheck)
validate-frontend: lint-frontend typecheck-frontend
    @echo ""
    @echo "✓ All frontend validation checks passed!"

# Run all validation checks (backend + frontend)
validate-all: validate-backend validate-frontend
    @echo ""
    @echo "✓ ALL validation checks passed!"

# ============================================================
# Documentation
# ============================================================

# Serve documentation locally with hot reload
docs-serve:
    cd apps/docs && uv run mkdocs serve

# Build documentation (includes OpenAPI and TypeDoc generation)
docs-build:
    cd apps/docs && bash scripts/build.sh

# Generate OpenAPI specification only
docs-generate-openapi:
    cd apps/docs && bash scripts/generate-openapi.sh

# Generate TypeScript documentation only
docs-generate-typedoc:
    cd apps/docs && bash scripts/generate-typedoc.sh

# Build docs Docker image
docs-docker-build:
    {{COMPOSE}} --profile docs build docs

# Start docs service in Docker
docs-docker-up:
    {{COMPOSE}} --profile docs up docs -d

# Stop docs service in Docker
docs-docker-down:
    {{COMPOSE}} --profile docs down

# ============================================================
# ECS Operations (prod/staging run on ECS Fargate, cluster "mosaic")
# See infra/LEAN-RUNTIME.md. Requires AWS credentials; ecs-exec also needs the
# session-manager-plugin.
# ============================================================

# Show running/desired count, task definition and rollout state of core-api and web
ecs-status env="prod":
    @aws ecs describe-services --region {{AWS_REGION}} --cluster mosaic \
      --services mosaic-{{env}}-core-api mosaic-{{env}}-web \
      --query 'services[].{service:serviceName,running:runningCount,desired:desiredCount,taskDefinition:taskDefinition,rollout:deployments[?status==`PRIMARY`]|[0].rolloutState}' \
      --output table

# Tail CloudWatch logs (svc: core-api | web | migrate)
ecs-logs env="prod" svc="core-api":
    aws logs tail /mosaic/{{env}}/{{svc}} --region {{AWS_REGION}} --follow --format short

# Open a shell in the running core-api task via ECS Exec
ecs-exec env="prod":
    #!/usr/bin/env bash
    set -euo pipefail
    TASK=$(aws ecs list-tasks --region {{AWS_REGION}} --cluster mosaic \
      --service-name mosaic-{{env}}-core-api --query 'taskArns[0]' --output text)
    if [ -z "$TASK" ] || [ "$TASK" = "None" ]; then
      echo "No running core-api task in {{env}} (is staging up? try: just staging-up)" >&2
      exit 1
    fi
    aws ecs execute-command --region {{AWS_REGION}} --cluster mosaic --task "$TASK" \
      --container core-api --interactive --command /bin/sh

# Scale staging up (auto-stops after 2 hours)
staging-up:
    gh workflow run staging-up.yml --ref develop

# Scale staging down to zero
staging-down:
    gh workflow run staging-down.yml --ref develop

# ============================================================
# Utilities
# ============================================================

# Count lines of code in the repository
count-lines:
    cloc --exclude-dir='.claude,.git,.github,.local,.worktrees,.mypy_cache,node_modules,.pytest_cache,.ruff_cache,.venv'  .
