# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Mosaic Life is a memorial stories platform that allows users to create, share, and preserve life stories and memories. The project uses a consolidated MVP architecture (Option B) that will evolve into a microservices architecture over time.

**Current Phase:** MVP development with consolidated Core API service
**Target:** Multi-service architecture with plugin extensibility

## Architecture

### Simplified MVP Architecture (Current - Active)

**See: [docs/architecture/MVP-SIMPLIFIED-ARCHITECTURE.md](docs/architecture/MVP-SIMPLIFIED-ARCHITECTURE.md)**

The MVP uses a **simplified stack** to enable rapid delivery:

- **Core API Service** (Python/FastAPI): Single consolidated backend with all business logic
- **Web App** (React/TypeScript/Vite): SPA with TanStack Query, Zustand, React Router
- **PostgreSQL**: Primary database for all data (users, legacies, stories, media references)
- **S3**: Media storage (images, videos)
- **Amazon Bedrock**: AI model access, called directly from core-api via the alias catalog `services/core-api/app/config/bedrock_models.yaml`
- **Runtime**: ECS on Fargate (cluster `mosaic`), one shared ALB, RDS PostgreSQL 16 (`db.t4g.micro`); CDK in `infra/cdk`. See [infra/LEAN-RUNTIME.md](infra/LEAN-RUNTIME.md)
- **Google OAuth**: User authentication (no Cognito)

**What we're NOT using (deferred to future phases)**:
- ❌ OpenSearch / Elasticsearch (using Postgres search)
- ❌ SNS/SQS event bus (direct database writes)
- ❌ LiteLLM proxy (no longer deployed; core-api calls Bedrock directly)
- ❌ Neptune / separate graph database (retired; the knowledge layer is PostgreSQL, see ADR 0003)
- ❌ EKS / Kubernetes (production moved to ECS Fargate 2026-11-28; return path in [infra/EKS-RETURN.md](infra/EKS-RETURN.md))
- ❌ Module Federation plugins (deferred)
- ❌ Microservices decomposition (single service)

### Target Architecture (Future - Archived)

Complex features documented in [docs/architecture/target/](docs/architecture/target/) will be added only when:
- Users explicitly request the capability
- Simple approach fails at scale
- Cost/benefit analysis justifies the complexity

**Migration path**: See MVP-SIMPLIFIED-ARCHITECTURE.md for when and how to add OpenSearch, Neo4j, microservices, etc.

### Key Architectural Decisions

1. **PostgreSQL for everything** - Search, relationships, all data (no distributed systems)
2. **Google OAuth** - Simpler and free vs Cognito
3. **Single-tenant** design; multi-tenancy deferred
4. **Vite + React Router** for web app (Next.js only for future marketing site)
5. **Direct API calls** - No proxies, no message queues (simplicity over theoretical scalability)
6. **Separate backend/frontend** - Independent deployment and scaling
7. **ECS Fargate + CDK** for production (Helm charts kept dormant for an EKS return path)

## Operational Guidelines

### Local Development: Docker Compose Only

**CRITICAL:** Always use `docker compose` for local development. Never use standalone `docker` CLI commands without compose context.

```bash
# ✅ CORRECT - Use docker compose
docker compose -f infra/compose/docker-compose.yml up -d
docker compose exec core-api bash
docker compose exec postgres psql -U postgres -d mosaic
docker compose logs -f core-api

# ❌ WRONG - Never use standalone docker commands
docker exec -it <container> ...
docker run ...
docker build ...
```

### Python: Always Use uv

**CRITICAL:** All Python operations must use `uv` to ensure consistent environment, dependencies, and configuration.

```bash
# ✅ CORRECT - Use uv for all Python operations
uv run python -m app.main
uv run pytest
uv run alembic upgrade head
uv sync  # Install dependencies

# ❌ WRONG - Never use pip or raw python directly
pip install ...
python -m pytest
python -m app.main
```

**Python exception syntax:** Always use a parenthesized exception tuple for multiple
exception types, for example `except (ValueError, AttributeError, TypeError):`.
Do not use PEP 758 comma-separated exception syntax such as
`except ValueError, AttributeError, TypeError:`; parenthesized tuples remain
clear across supported runtimes and prevent reviewer/build ambiguity.

### Production Deployment: ECS release workflow + CDK

Production runs on ECS Fargate (moved from EKS on 2026-11-28; see [infra/LEAN-RUNTIME.md](infra/LEAN-RUNTIME.md)). Production changes flow through the repository:

1. **All changes must be committed to the repository** - No manual changes to ECS services, task definitions or CDK-owned resources in production
2. **GitHub Actions validates** - Build must pass, tests must succeed
3. **Release workflow deploys** - `build-push.yml` job `deploy-ecs` registers task definitions, runs the `migrate` one-off task, updates core-api then web, and verifies stability (push to `develop` -> staging, `main` -> prod). Infrastructure changes deploy via `cdk-deploy.yml` (`cdk deploy --all`).

**Allowed production tools** (for inspection/debugging only, not configuration):
- `aws ecs` / `aws logs` / `aws cloudwatch` - Describe services, ECS Exec, view logs, metrics and alarms
- `aws` - Check other AWS resources
- `cdk diff` / `cdk synth` - Preview infrastructure changes (deploys go through CI)
- `gh` - GitHub operations
- `git` - Version control

`kubectl`, `argocd` and `helm` no longer apply to production. The Helm charts and the `mosaic-stories/gitops` repo are kept dormant for a possible return to EKS ([infra/EKS-RETURN.md](infra/EKS-RETURN.md)).

### Infrastructure References

- **Core infrastructure** (VPC, Route53 zone, IAM, GitHub OIDC deploy roles; formerly also EKS): https://github.com/mosaic-stories/infrastructure (local: `/apps/mosaic-life-infrastructure`)
- **Application deployment** (ECS/ALB/RDS CDK stacks, release scripts): Managed in this repository under `infra/` ([LEAN-RUNTIME.md](infra/LEAN-RUNTIME.md), [DEPLOYMENT.md](infra/DEPLOYMENT.md))
- **EKS return path** (dormant Helm charts + `mosaic-stories/gitops`): [infra/EKS-RETURN.md](infra/EKS-RETURN.md)

### Production URLs

- **Web Application:** https://mosaiclife.me
- **Core API:** https://api.mosaiclife.me (also https://mosaiclife.me/api/)

## Common Development Commands

### Full Stack Development

```bash
# Start all services with Docker Compose
docker compose -f infra/compose/docker-compose.yml up -d

# View logs
docker compose -f infra/compose/docker-compose.yml logs -f core-api
docker compose -f infra/compose/docker-compose.yml logs -f web

# Reset everything
docker compose -f infra/compose/docker-compose.yml down
docker volume prune -f
docker compose -f infra/compose/docker-compose.yml up -d
```

### Frontend Development

```bash
cd apps/web

# Install dependencies
npm install

# Start dev server (runs on http://localhost:5173)
npm run dev

# Run tests
npm run test          # Unit tests (Vitest)
npm run test:e2e      # E2E tests (Playwright)

# Build
npm run build

# Lint
npm run lint
```

### Backend Development

```bash
cd services/core-api

# Install dependencies (uv manages the virtual environment automatically)
uv sync

# Run migrations
uv run alembic upgrade head

# Create new migration
uv run alembic revision --autogenerate -m "description"

# Start dev server (runs on http://localhost:8080)
uv run python -m app.main

# Run tests
uv run pytest

# Run with specific log level
LOG_LEVEL=debug uv run python -m app.main

# REQUIRED VALIDATION (run before committing)
just validate-backend    # Runs both ruff + mypy

# Or run individually:
just lint-backend        # Ruff linting
just format-backend      # Ruff format checking
just typecheck-backend   # MyPy type checking
just lint-fix-backend    # Auto-fix ruff issues + format code
```

### Database Operations

```bash
# Connect to local PostgreSQL (via docker compose)
docker compose -f infra/compose/docker-compose.yml exec postgres psql -U postgres -d mosaic

# Run SQL file
docker compose -f infra/compose/docker-compose.yml exec -T postgres psql -U postgres -d mosaic < script.sql

# Backup database
docker compose -f infra/compose/docker-compose.yml exec postgres pg_dump -U postgres mosaic > backup.sql

# Connection details (local):
# Host: localhost, Port: 25432
# Database: mosaic, User: postgres, Password: postgres
```

### Knowledge Layer (PostgreSQL)

Extracted people, places, events and relationships live in PostgreSQL (`kg_nodes`, `kg_claims`, `kg_claim_evidence`, `kg_claim_votes`, plus the `kg_edges` view). There is no separate graph database; see [ADR 0003](docs/adr/0003-postgres-knowledge-store.md). Two flags control it:

- `KNOWLEDGE_EXTRACTION_ENABLED` - gather entities and claims when a story is saved
- `GRAPH_AUGMENTATION_ENABLED` - AI context reads the knowledge layer

```bash
# Inspect the knowledge tables locally
docker compose -f infra/compose/docker-compose.yml exec postgres psql -U postgres -d mosaic -c "select type, name from kg_nodes limit 10"
```

### World API (experimental)

Apps read the knowledge layer through `/api/world/v1` (snapshot, incremental sync, SSE events, app state). Full guide: [apps/docs/docs/developer-guide/world-api.md](apps/docs/docs/developer-guide/world-api.md). Rules to keep:

- **Change log.** `world_heads` and `world_changes` record what changed per legacy. Any write path that can change what a member sees of a legacy (stories, claims, entities, membership, names, app state) must call `note_change` (or `note_story_fanout` for stories) next to the write, before the commit. The test tripwire (`tests/world_tripwire.py`) fails a commit that touches tracked models without it; bulk statements bypass it and need direct tests.
- **New images.** A new image is held back from non-owners until `prepared_at` is set, and `media.created` is noted by the `photo.details` job at that point, not at confirm.
- **App state** lives in `app_registrations` and `app_state`. It never references or writes `kg_*` tables.
- **Questions** (`GET /questions` and two writes) derive only from the caller's own world view. Replies live in `question_responses`, not in `kg_*` or app state, and note no change.
- `WORLD_EVENTS_ENABLED` turns the SSE endpoint on (503 when off). It is `true` in `infra/config/runtime-env/` for staging and prod; set it to `"false"` to stop streams without a code change.
- The contract is `contracts/world-v1.openapi.json` and the client types are `apps/web/src/sdk/world/schema.d.ts`. After changing a World route, run `just world-openapi` then `just world-sdk`; CI (`world-contract`) fails on drift. Only `apps/web/src/sdk/world/` may name a `/api/world` path.

### Background jobs

Queued work lives in the `jobs` table in PostgreSQL. A loop in core-api (`app/jobs/`) claims rows with `FOR UPDATE SKIP LOCKED`; there is no broker. Rules to keep:

- **Enqueue in the same transaction.** `enqueue(db, kind, payload, user_id=…)` adds the job to the caller's session and never commits. Call it next to the change that needs the work, so the job exists only if the change does.
- **Register a kind** with `@job_kind(name, payload_model=…, priority=…, max_concurrent=…, needs_provider=…, on_waiting=…, on_failed=…)`. Lower `priority` runs first; `max_concurrent` caps the kind across all tasks. A periodic kind uses `@periodic_job(name, every=…)`.
- **Handlers are `async def handler(ctx, payload)`.** They must be idempotent, since a job can run again after a lost lease, and call `ctx.heartbeat()` between steps.
- **Provider kinds declare `needs_provider`** (a check registered with `register_provider_check`), so they enter `waiting` instead of failing when the provider is unavailable. Kinds without it never wait.
- **Import the kind module from `app/main.py`.** The worker claims only kinds registered in its own process.
- `JOBS_WORKER_ENABLED` turns the in-process worker off. It defaults to `true`, is `true` in compose, staging and prod. Captures enqueue jobs whether or not a worker runs, so keep it on wherever capture is enabled.
- `python -m app.jobs` runs the worker alone, in its own process, with the same kinds.

### Documentation Development

```bash
cd apps/docs

# Install dependencies
uv sync
npm install

# Serve docs locally with hot reload (runs on http://localhost:8000)
uv run mkdocs serve

# Build documentation (includes OpenAPI and TypeDoc generation)
bash scripts/build.sh

# Generate OpenAPI spec only
bash scripts/generate-openapi.sh

# Generate TypeDoc only
bash scripts/generate-typedoc.sh
```

Or use just commands:

```bash
just docs-serve           # Serve locally
just docs-build           # Full build
just docs-generate-openapi # Generate OpenAPI spec
just docs-generate-typedoc # Generate TypeDoc
just docs-docker-build    # Build Docker image
just docs-docker-up       # Run in Docker
```

## Important Documentation

Read these documents in order of precedence when guidance conflicts:

1. **AGENTS.md** - Engineering assistant playbook and operating principles
2. **docs/developer/SPEC-DRIVEN-WORKFLOW.md** - How changes move from idea to production (OpenSpec)
3. **docs/project/PROJECT-ASSESSMENT.md** - Why we simplified the architecture
4. **docs/architecture/MVP-SIMPLIFIED-ARCHITECTURE.md** - Current active architecture (READ THIS)
5. **docs/project/MVP-SIMPLIFIED-EXECUTION-PLAN.md** - 9-week implementation plan
6. **docs/developer/CODING-STANDARDS.md** - Style, testing, libraries, security
7. **docs/developer/LOCAL.md** - Local development setup
8. **docs/architecture/target/** - Future complex architecture (archived, not active)

Living capability specs (current system behavior) live in **openspec/specs/** and are updated only by archiving OpenSpec changes.

## Technology Stack

### Frontend
- **Framework:** React 18 + TypeScript (strict mode)
- **Build:** Vite (fast dev server, HMR)
- **Routing:** React Router
- **State:** TanStack Query (server state) + Zustand (UI state)
- **Editor:** TipTap (ProseMirror-based) with Markdown sync
- **Validation:** zod
- **Testing:** Vitest, React Testing Library, Playwright
- **Package Manager:** pnpm

### Backend
- **Framework:** FastAPI + Uvicorn
- **Validation:** Pydantic v2
- **Database:** SQLAlchemy 2.x + Alembic (PostgreSQL)
- **Search:** OpenSearch Python client
- **Messaging:** boto3 (SNS/SQS), aioboto3 for async
- **HTTP Client:** httpx with tenacity for retries
- **Testing:** pytest, pytest-asyncio, schemathesis
- **Package Manager:** uv (required - never use pip directly)

### Infrastructure
- **Container Registry:** ECR
- **IaC:** AWS CDK (`infra/cdk`); Helm charts kept dormant for an EKS return path
- **Deployment:** ECS Fargate via the `deploy-ecs` release job in GitHub Actions
- **CI/CD:** GitHub Actions
- **Observability:** Structured JSON logs to CloudWatch Logs, CloudWatch dashboard/alarms in production (OpenTelemetry + Jaeger and Prometheus run locally only)

## Development Workflow

### Spec-Driven Development (OpenSpec)

**Canonical reference: [docs/developer/SPEC-DRIVEN-WORKFLOW.md](docs/developer/SPEC-DRIVEN-WORKFLOW.md)** — read it before starting non-trivial work.

All non-trivial changes flow through [OpenSpec](https://openspec.dev):

1. **Propose** (`/opsx:propose`) — create a change with proposal.md (what/why, non-goals, open questions), design.md (how; 1–3 approach options with trade-offs for anything non-obvious), tasks.md (steps sized to < 400 LOC PRs), and spec deltas against `openspec/specs/`.
2. **Approve** — a human answers every open question and selects an approach **before** implementation starts.
3. **Apply** (`/opsx:apply`) — implement tasks in order; each task ends with its validation gate.
4. **Archive** (`/opsx:archive`) — after merge, fold spec deltas into the living specs in `openspec/specs/`.

Skip the proposal only for: internal refactors with no behavior change, test additions, doc fixes, CI fixes that don't affect deploy behavior.

`docs/plans/` is legacy (read-only history from the pre-OpenSpec workflow). Do not add new documents there. `docs/design/` holds design reviews that feed requirements into proposals.

Use the **TodoWrite tool** to track progress on multi-step tasks.

### Code Standards

- **TypeScript:** Strict types, no `any`, ESLint + Prettier
- **Python:** Type hints, Black formatting, Ruff linting, MyPy strict checks
- **Validation Required:** ALL backend changes must pass `just validate-backend` before committing
- **Commits:** Conventional Commits format (`feat:`, `fix:`, `chore:`, `docs:`)
- **PRs:** Target < 400 LOC, squash-merge, link to GitHub Issue
- **Testing:** ≥80% coverage, tests required for all new features

### Security Requirements

- Never commit secrets (use AWS Secrets Manager + External Secrets)
- Sanitize all user content with DOMPurify/rehype-sanitize
- Validate inputs: zod (frontend), Pydantic (backend)
- Use httpOnly cookies for auth (no localStorage for tokens)
- Enforce strict CSP with explicit plugin origins
- No `dangerouslySetInnerHTML` except in sanctioned sanitized renderer

### Observability Standards

- **Traces:** OpenTelemetry spans for major operations (`story.create`, `story.update`, `media.upload`, `search.query`, `ai.stream`)
- **Metrics:** Prometheus format with labels: `service`, `component`, `version`
- **Logs:** Structured JSON with fields: `ts`, `level`, `service`, `component`, `version`, `request_id`, `user_id`, `path`, `status`, `latency_ms`

## Plugin Development (Future)

Plugins are currently deferred to post-MVP. The target architecture supports:

- **Backend:** Python microservice with FastAPI, `/manifest`, `/healthz`, `/readyz` endpoints
- **Frontend:** Module Federation remote exposing React components
- **Deployment:** Helm chart with NetworkPolicy, RBAC, probes
- **Registration:** Self-registration handshake with core or static config
- **Capabilities:** Least-privilege permissions declared in `plugin.yaml`

See `docs/architecture/PLUGIN-ARCHITECTURE.md` for complete specifications.

## Key Patterns and Conventions

### Authentication (Current MVP)

Basic session-based auth with plans to evolve to:

- **OIDC via BFF pattern** with Authorization Code + PKCE
- **httpOnly cookies** (SameSite=Lax)
- **CSRF protection** via Origin checks + double-submit token
- `/me` endpoint for session state

### Event-Driven Architecture

All domain events use the standard envelope:

```json
{
  "id": "ulid",
  "type": "StoryCreated|StoryUpdated|...",
  "version": 1,
  "occurred_at": "RFC3339",
  "tenant_id": "...",
  "actor_id": "user|service|plugin",
  "resource": { "kind": "Story", "id": "..." },
  "correlation_id": "trace/span id",
  "payload": { /* type-specific */ }
}
```

- Use **Transactional Outbox** pattern in Postgres
- Publish to SNS with idempotency keys
- Consumers read from SQS and process idempotently

### Search Implementation

OpenSearch indexes with tenant isolation:

- **stories-v1:** tenant_id, legacy_id, title, body, tags, timestamps, ACL
- **Hybrid search ready:** keyword + k-NN vectors for future RAG
- **Indexer pattern:** MVP indexes on write; will extract to event-driven consumer

### API Design

- **External (BFF):** REST for CRUD with optional GraphQL later
- **Internal:** REST/HTTP for service-to-service
- **Pagination:** Cursor-based
- **Errors:** Consistent error envelope with type/detail/trace_id
- **Caching:** ETag/If-None-Match support

## File Structure

```
/
├── apps/
│   ├── web/              # React + Vite frontend
│   │   ├── src/
│   │   │   ├── app/      # App shell, routes
│   │   │   ├── components/ # Shared UI components
│   │   │   ├── features/ # Feature modules (editor, ai-chat, media, search)
│   │   │   ├── lib/      # Utilities (http client, sanitizer, otel)
│   │   │   └── api/      # Generated API clients (future)
│   │   └── package.json
│   └── docs/             # MkDocs documentation site
│       ├── docs/         # Markdown content
│       ├── scripts/      # Build scripts (generate-openapi.sh, generate-typedoc.sh, build.sh)
│       ├── mkdocs.yml    # MkDocs configuration
│       ├── pyproject.toml # Python dependencies (mkdocs, mkdocs-material)
│       ├── package.json  # Node dependencies (typedoc)
│       └── Dockerfile    # Multi-stage Docker build
├── services/
│   └── core-api/         # FastAPI backend (MVP consolidated service)
│       ├── app/
│       │   ├── adapters/ # SearchAdapter, AIAdapter, EventPublisher
│       │   ├── models/   # SQLAlchemy models
│       │   ├── routes/   # API endpoints
│       │   └── main.py
│       ├── alembic/      # Database migrations
│       └── pyproject.toml
├── infra/
│   ├── helm/             # Helm charts (dormant; EKS return path)
│   ├── compose/          # docker-compose.yml for local dev
│   ├── cdk/              # AWS CDK: ECS runtime, ALB, RDS, DNS, alarms
│   └── config/           # runtime-env/{prod,staging}.yaml (non-secret env)
├── packages/
│   └── shared-types/     # Shared TypeScript types
├── openspec/             # OpenSpec: living specs + in-flight changes (see SPEC-DRIVEN-WORKFLOW.md)
├── docs/
│   ├── architecture/     # Architecture documentation
│   ├── developer/        # Developer guides (incl. SPEC-DRIVEN-WORKFLOW.md)
│   ├── design/           # Design reviews & research (requirement sources)
│   ├── adr/              # Architecture Decision Records
│   ├── plans/            # LEGACY pre-OpenSpec plans (read-only; do not add)
│   └── project/          # Project planning documents
├── AGENTS.md             # Engineering assistant playbook
└── CLAUDE.md             # This file
```

## Local Environment

**Services and Ports:**
- Frontend (dev): http://localhost:5173
- Frontend (prod build): http://localhost:3001
- Backend API: http://localhost:8080
- LiteLLM Proxy: http://localhost:14000
- Documentation: http://localhost:8000 (via docker compose --profile docs)
- PostgreSQL: localhost:25432
- OpenSearch: http://localhost:9200
- Localstack (AWS): http://localhost:4566
- Jaeger UI: http://localhost:16686

**Default Credentials:**
- PostgreSQL: postgres/postgres (database: mosaic)
- OpenSearch: No auth (security disabled for local dev)

## Common Issues

### Port Conflicts
Modify port mappings in `infra/compose/docker-compose.yml` if ports are already in use.

### Database Connection Issues
```bash
docker compose -f infra/compose/docker-compose.yml down
docker volume prune
docker compose -f infra/compose/docker-compose.yml up -d postgres
```

### OpenSearch Memory Issues
Increase Docker memory to 4GB+ or adjust heap settings in docker-compose.yml.

### Migration Conflicts
```bash
cd services/core-api

# Rollback one migration
uv run alembic downgrade -1

# Reset to base
uv run alembic downgrade base

# Re-apply
uv run alembic upgrade head
```

## Notes for AI Assistants

When working with this codebase:

### Critical Operational Rules

1. **Docker Compose only** - Never use standalone `docker` CLI. Always use `docker compose -f infra/compose/docker-compose.yml ...`
2. **uv for Python** - Never use `pip`, `python`, or `venv` directly. Always use `uv run ...` or `uv sync`
3. **Validate all backend changes** - Run `just validate-backend` before completing any backend task. All code must pass ruff and mypy checks.
4. **Repo-driven production** - All production changes go through the repo (release workflow + CDK). No manual changes to ECS services or CDK-owned resources; `kubectl`/`argocd`/`helm` no longer apply to prod

### Architecture Guidelines

5. **Spec-driven first** - Non-trivial work flows through OpenSpec (`/opsx:propose` → approve → `/opsx:apply` → `/opsx:archive`); see docs/developer/SPEC-DRIVEN-WORKFLOW.md and AGENTS.md for approval rules
6. **Follow adapter patterns** even in MVP - this enables future service extraction
7. **Use OpenSearch** (not Elasticsearch) - this is a key architectural anchor
8. **Prefer SSE for streaming** - WebSockets are deferred
9. **Design for single-tenant** but keep APIs forward-compatible with tenant_id
10. **Emit OTel spans** for all significant operations

### Security & Quality

11. **Never commit secrets** - use AWS Secrets Manager references
12. **Sanitize user content** before rendering
13. **Validate before completing** - `just validate-backend` / `just validate-frontend` (or `just validate-all`), plus tests for new behavior
14. **Verify, don't just validate** - drive the affected flow in the running compose stack and observe the behavior before calling work done
15. **Use TodoWrite** for multi-step tasks
16. **Target < 400 LOC per PR** - split larger changes; reference the OpenSpec change ID in the PR

### Infrastructure Context

- **Core infrastructure repo:** `/apps/mosaic-life-infrastructure` (VPC, Route53, IAM, deploy roles)
- **Application infra:** Managed in this repo under `infra/` (CDK, ECS release scripts; Helm charts dormant)
- **Production URLs:** https://mosaiclife.me (web), https://api.mosaiclife.me (API)

## Additional Resources

- **Project Vision:** docs/project/VISION.md
- **MVP Execution Plan:** docs/project/MVP-EXECUTION-PLAN.md
- **API Design:** docs/architecture/API-DESIGN.md
- **Data Design:** docs/architecture/DATA-DESIGN.md
- **GitHub Project:** https://github.com/orgs/mosaic-stories/projects/1
- **Repository:** https://github.com/mosaic-stories/mosaic-life
