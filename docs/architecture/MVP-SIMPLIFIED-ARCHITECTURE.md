# Mosaic Life - Simplified MVP Architecture

**Version**: 1.0
**Status**: Active (MVP Implementation)
**Last Updated**: 2026-11-28 (runtime moved to ECS Fargate)
**Target**: 3-month MVP delivery

---

## Executive Summary

This document describes the **simplified architecture** for Mosaic Life MVP. It is intentionally minimal to enable rapid delivery while preserving core user value: helping families capture and preserve stories about loved ones.

**Key Principles**:
- ✅ Simple, proven technology stack
- ✅ Separate backend and frontend services
- ✅ PostgreSQL for all data (no distributed systems)
- ✅ Direct integrations (no middleware/proxies)
- ✅ Deploy to ECS Fargate with one small RDS instance (EKS return path kept; see [Migration Path](#migration-path))
- ✅ Clear migration path to add complexity when needed

**What We're NOT Building (Yet)**:
- ❌ OpenSearch / Elasticsearch
- ❌ Separate graph database (Neptune retired 2026-11; extracted knowledge lives in PostgreSQL `kg_*` tables, see [ADR 0003](../adr/0003-postgres-knowledge-store.md))
- ❌ SNS/SQS event bus
- ❌ LiteLLM proxy (no longer deployed; core-api calls Bedrock directly)
- ❌ Microservices decomposition
- ❌ Plugin system / Module Federation
- ❌ Multi-tenancy
- ❌ Federation between instances

These features are **deferred** until we have proven user demand. See [Migration Path](#migration-path) for when and how to add them.

---

## System Overview

### High-Level Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    Internet Users                        │
└────────────────────┬────────────────────────────────────┘
                     │ HTTPS
                     ▼
┌─────────────────────────────────────────────────────────┐
│          Application Load Balancer (ALB)                 │
│  - HTTPS termination (ACM certificate), shared ALB       │
│  - Path-based routing:                                   │
│    • /api/*  → Backend Service                           │
│    • /auth/* → Backend Service                           │
│    • /*      → Frontend Service                          │
└────────────┬────────────────────────────────────────────┘
             │
      ┌──────┴───────┐
      │              │
      ▼              ▼
┌──────────────┐  ┌──────────────────────────────────┐
│   Frontend   │  │   Backend (core-api)             │
│   (web)      │  │   - FastAPI + Uvicorn            │
│              │  │   - Google OAuth handler         │
│   React SPA  │  │   - REST APIs                    │
│   - Vite     │  │   - Session management           │
│   - Static   │  │   - Business logic               │
│     assets   │  │   - S3 presigned URLs            │
│              │  │   - Direct Bedrock calls         │
└──────────────┘  └─────────┬────────────────────────┘
                            │
                   ┌────────┼────────┐
                   │        │        │
                   ▼        ▼        ▼
              ┌─────────┐ ┌─────┐ ┌──────────────┐
              │   RDS   │ │ S3  │ │ Google OAuth │
              │Postgres │ │Media│ │     API      │
              │         │ │     │ │              │
              └─────────┘ └─────┘ └──────────────┘
```

### Component Responsibilities

| Component | Technology | Purpose | Scaling Strategy |
|-----------|-----------|---------|------------------|
| **Frontend** | React 18 + Vite | User interface, static assets | Fargate service (Spot) |
| **Backend** | FastAPI + Uvicorn | API, business logic, auth | Fargate service, 0.5 vCPU / 1 GB |
| **Database** | PostgreSQL 16 (RDS) | All persistent data | Vertical (upgrade instance) |
| **Storage** | S3 | Media files (images, videos) | Infinite (AWS-managed) |
| **Auth Provider** | Google OAuth 2.0 | User authentication | External (Google-managed) |

---

## Technology Stack

### Backend

**Framework**: FastAPI 0.115+
- Modern Python async framework
- Automatic OpenAPI documentation
- Built-in data validation (Pydantic)
- Fast performance (~20k req/sec with Uvicorn)

**Runtime**: Python 3.15.2
- Modern language features
- Type hints for safety
- Excellent library ecosystem

**Database ORM**: SQLAlchemy 2.0
- Mature ORM with type hints
- Async support
- Migration tool: Alembic

**Key Libraries**:
```python
fastapi>=0.115.0          # Web framework
uvicorn[standard]>=0.30   # ASGI server
pydantic>=2.8             # Data validation
sqlalchemy>=2.0           # Database ORM
alembic>=1.13             # Migrations
psycopg[binary]>=3.0      # Postgres driver (async)
authlib>=1.3              # OAuth client
httpx>=0.27               # HTTP client (for Google API)
boto3>=1.34               # AWS SDK (S3)
python-multipart>=0.0.9   # File upload support
itsdangerous>=2.2         # Secure cookies
python-jose[cryptography] # JWT (optional)
```

**Why FastAPI?**
- Native async/await support
- Automatic API documentation
- Type safety with Pydantic
- Fast development iteration
- Easy to test

### Frontend

**Framework**: React 18
- Mature, well-supported
- Large ecosystem
- Great developer experience

**Build Tool**: Vite 5
- Fast dev server (<1s HMR)
- Optimized production builds
- Simple configuration

**Routing**: React Router 6
- Standard for React SPAs
- Type-safe with TypeScript
- Nested routes support

**State Management**:
- **TanStack Query** (React Query) - Server state caching
- **Zustand** - Local UI state (lightweight, <1KB)

**Key Libraries**:
```json
{
  "react": "^18.3.1",
  "react-dom": "^18.3.1",
  "react-router-dom": "^6.26",
  "@tanstack/react-query": "^5.51",
  "zustand": "^4.5",
  "@tiptap/react": "^2.6",         // Rich text editor (Phase 2)
  "dompurify": "^3.1",             // Sanitization
  "marked": "^12.0"                // Markdown rendering
}
```

**Why React + Vite?**
- Fast development with instant HMR
- Simple deployment (static files)
- No SSR complexity (not needed for authenticated app)
- Large talent pool

### Database

**Engine**: PostgreSQL 16 (Amazon RDS)
- Mature, reliable RDBMS
- Built-in full-text search (`to_tsvector`)
- JSONB for flexible fields
- Excellent performance for <100k rows

**Instance**:
- Shared `mosaic-lean-db` (`db.t4g.micro`) with databases `core` (prod) and `core_staging`

**Features Used**:
- Foreign keys for relationships
- Indexes for performance
- Triggers for auto-updates (e.g., `updated_at`)
- Full-text search (Phase 2)

**Why PostgreSQL?**
- Handles all MVP requirements (users, stories, relationships)
- Full-text search built-in (no need for separate search service)
- Rock-solid reliability
- Well-understood by team

### Storage

**Service**: Amazon S3
- Standard storage class
- Versioning enabled
- Lifecycle policies (delete untagged objects after 90 days)

**Buckets**:
- `mosaic-life-media-dev`
- `mosaic-life-media-staging`
- `mosaic-life-media-prod`

**Why S3?**
- Industry standard for object storage
- Cheap ($0.023/GB/month)
- Highly durable (99.999999999%)
- Integrates with CloudFront (future CDN)

### Authentication

**Provider**: Google OAuth 2.0
- Authorization Code + PKCE flow
- Scopes: `openid email profile`
- Session stored in httpOnly cookies

**Why Google OAuth?**
- Free (no per-user costs like Cognito)
- Users already have Google accounts
- Trusted brand
- Simple integration with `authlib`

**Session Management**:
- Signed cookies (using `itsdangerous`)
- httpOnly, secure, SameSite=Lax
- 7-day expiration
- Stored session data in database (for multi-pod deployments)

---

## Data Model

### Core Tables

**Users**
```sql
CREATE TABLE users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email TEXT UNIQUE NOT NULL,
  google_id TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  avatar_url TEXT,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_users_email ON users(email);
CREATE INDEX idx_users_google_id ON users(google_id);
```

**Legacies**
```sql
CREATE TABLE legacies (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL,
  birth_date DATE,
  death_date DATE,
  biography TEXT, -- Short bio, optional
  created_by UUID NOT NULL REFERENCES users(id),
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_legacies_name ON legacies(name);
CREATE INDEX idx_legacies_created_by ON legacies(created_by);
```

**Legacy Members** (Access Control)
```sql
CREATE TABLE legacy_members (
  legacy_id UUID REFERENCES legacies(id) ON DELETE CASCADE,
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL DEFAULT 'member',
    -- 'creator': Can manage members, delete legacy
    -- 'editor': Can write/edit stories
    -- 'member': Can read based on story visibility
    -- 'pending': Awaiting approval
  joined_at TIMESTAMPTZ DEFAULT now(),
  PRIMARY KEY (legacy_id, user_id)
);

CREATE INDEX idx_legacy_members_user ON legacy_members(user_id);
CREATE INDEX idx_legacy_members_legacy ON legacy_members(legacy_id);
```

**Stories**
```sql
CREATE TABLE stories (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  legacy_id UUID NOT NULL REFERENCES legacies(id) ON DELETE CASCADE,
  author_id UUID NOT NULL REFERENCES users(id),
  title TEXT NOT NULL,
  content TEXT NOT NULL, -- Markdown format
  visibility TEXT NOT NULL DEFAULT 'private',
    -- 'public': Anyone can read
    -- 'private': Only legacy members can read
    -- 'personal': Only author can read
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_stories_legacy_created ON stories(legacy_id, created_at DESC);
CREATE INDEX idx_stories_author ON stories(author_id);
CREATE INDEX idx_stories_visibility ON stories(visibility);
```

**Media**
```sql
CREATE TABLE media (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id),
  legacy_id UUID REFERENCES legacies(id) ON DELETE SET NULL,
  s3_bucket TEXT NOT NULL,
  s3_key TEXT NOT NULL,
  filename TEXT NOT NULL,
  content_type TEXT NOT NULL,
  size_bytes BIGINT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now(),
  UNIQUE(s3_bucket, s3_key)
);

CREATE INDEX idx_media_user ON media(user_id);
CREATE INDEX idx_media_legacy ON media(legacy_id) WHERE legacy_id IS NOT NULL;
```

### Relationships

```
users (1) ──────────> (N) legacies [created_by]
users (N) ──────────> (N) legacies [via legacy_members]
legacies (1) ────────> (N) stories
users (1) ───────────> (N) stories [author]
users (1) ───────────> (N) media
legacies (1) ────────> (N) media [optional]
```

### Key Design Decisions

**Why no graph database (Neo4j)?**
- Legacy relationships are simple: user → legacy, legacy → stories
- PostgreSQL foreign keys handle this perfectly
- No need for complex traversals (e.g., "find all stories 3 degrees from person X")
- Can add Neo4j later if we need advanced relationship queries
- Extracted people, places, events and relationships are stored as reviewable claims in PostgreSQL (`kg_nodes`, `kg_claims`, `kg_claim_evidence`, `kg_claim_votes`, view `kg_edges`)

**Why no separate search index (OpenSearch)?**
- Search is simple: find legacies by name
- PostgreSQL `ILIKE` or `to_tsvector` handles this
- Can add OpenSearch later if we need semantic search or faceting

**Why UUIDs instead of integers?**
- Globally unique (no collisions across services if we split later)
- Non-sequential (don't leak growth rate)
- Compatible with distributed systems

**Why `visibility` enum instead of complex ACLs?**
- Covers 90% of use cases
- Simple to understand and enforce
- Can add fine-grained ACLs later if needed

---

## API Design

### RESTful Endpoints

**Authentication**
```
GET  /auth/google/login          Redirect to Google OAuth
GET  /auth/google/callback       OAuth callback handler
GET  /api/me                     Get current user (or 401)
POST /auth/logout                Clear session
```

**Legacies**
```
POST   /api/legacies                    Create legacy
GET    /api/legacies                    List user's legacies
GET    /api/legacies/search?q={name}    Search by name
GET    /api/legacies/{id}               Get legacy details
PUT    /api/legacies/{id}               Update legacy
DELETE /api/legacies/{id}               Delete legacy (creator only)
POST   /api/legacies/{id}/join          Request to join
POST   /api/legacies/{id}/members/{uid}/approve  Approve member
DELETE /api/legacies/{id}/members/{uid}          Remove member
```

**Stories**
```
POST   /api/stories                 Create story
GET    /api/stories?legacy_id={id}  List stories (filtered by visibility)
GET    /api/stories/{id}            Get story detail
PUT    /api/stories/{id}            Update story (author only)
DELETE /api/stories/{id}            Delete story (author or creator)
```

**Media**
```
POST /api/media/presign            Get presigned S3 upload URL
POST /api/media                    Register uploaded media
GET  /api/media?legacy_id={id}     List user's media
DELETE /api/media/{id}             Delete media
```

**AI Chat** (Phase 3)
```
POST /api/chat/stream              Stream AI response (SSE)
GET  /api/chat/conversations       List user's conversations
GET  /api/chat/conversations/{id}  Get conversation history
```

### Response Formats

**Success** (200/201):
```json
{
  "id": "uuid",
  "name": "Legacy Name",
  "created_at": "2025-01-15T10:30:00Z",
  ...
}
```

**Error** (4xx/5xx):
```json
{
  "error": {
    "code": "UNAUTHORIZED",
    "message": "You must be a legacy member to view this story",
    "details": null
  }
}
```

### Authorization Model

**Simple role-based access**:

```python
def check_legacy_access(db, user_id, legacy_id, required_role='member'):
    """
    Check if user has required role for legacy.
    Raises HTTPException(403) if unauthorized.

    Role hierarchy: creator > editor > member > pending
    """
    member = db.query(LegacyMember).filter(
        LegacyMember.legacy_id == legacy_id,
        LegacyMember.user_id == user_id
    ).first()

    if not member:
        raise HTTPException(403, "Not a member of this legacy")

    if member.role == 'pending':
        raise HTTPException(403, "Membership pending approval")

    role_hierarchy = {'creator': 3, 'editor': 2, 'member': 1}
    if role_hierarchy[member.role] < role_hierarchy[required_role]:
        raise HTTPException(403, f"Requires {required_role} role")

    return member
```

**Story visibility enforcement**:

```python
def list_legacy_stories(db, user_id, legacy_id):
    """
    List stories filtered by visibility rules:
    - Member sees: public + private + own personal stories
    - Non-member sees: only public stories
    """
    query = db.query(Story).filter(Story.legacy_id == legacy_id)

    member = db.query(LegacyMember).filter(
        LegacyMember.legacy_id == legacy_id,
        LegacyMember.user_id == user_id,
        LegacyMember.role != 'pending'
    ).first()

    if member:
        # Member sees public + private + own personal
        query = query.filter(
            or_(
                Story.visibility == 'public',
                Story.visibility == 'private',
                and_(Story.visibility == 'personal', Story.author_id == user_id)
            )
        )
    else:
        # Non-member sees only public
        query = query.filter(Story.visibility == 'public')

    return query.order_by(Story.created_at.desc()).all()
```

### World API foundation (experimental)

Apps read a legacy's knowledge through one versioned surface, `/api/world/v1/legacies/{legacy_id}`, authenticated with the session cookie and open to members only. Everything is PostgreSQL and in-process: no queue, no pub/sub. The developer guide ([World API](../../apps/docs/docs/developer-guide/world-api.md)) has the details; the decisions are in the `world-api-foundation` OpenSpec change and [ADR 0003](../adr/0003-postgres-knowledge-store.md).

- **Snapshot and sync.** `GET .../world` returns the entities, claims (an edge is a claim whose object is an entity), story summaries and users the caller may see, in one unpaged response. Visibility is the knowledge-read rule applied to the whole legacy. The response carries a weak ETag that is a digest of the caller's view, so a conditional request answers 304 whatever else happened in the legacy. `?since=<cursor>` returns only the items the change log names, in their current form, plus `present` (the ids still visible) so the client drops the rest. The cursor is encrypted (Fernet, key derived from the session secret) and bound to user, legacy and the `include` setting. A cursor that cannot be honored gets a full snapshot, not an error.
- **Change log.** `world_heads` holds a per-legacy counter and `world_changes` the changes noted under it (kind and reference, never content or actor). Write paths call `note_change`; a session commit hook advances the head and writes the rows in the same transaction, so a rollback leaves nothing and readers never see a gap. A test tripwire fails a commit that touches tracked models without a noted change. The log is not pruned yet.
- **Events.** `GET .../events` is a Server-Sent Events stream. One watcher per process polls `world_heads` every 2 seconds while streams are open. Each subscriber's view is re-evaluated separately, so a change the member cannot see sends nothing. A keep-alive comment goes out every 25 seconds, a stream ends after 10 minutes with a reconnect hint (the browser resumes with `Last-Event-ID`), and the limits are 4 streams per user and 200 per process (429). `WORLD_EVENTS_ENABLED=false` answers 503; the web client then syncs when the tab regains focus.
- **Hidden-change rule.** A caller is never told that something changed unless something they can see changed: cursors are unreadable, ETags digest the caller's view, and delta responses and events are filtered per caller. A deleted item and a hidden one look the same.
- **App state.** `app_registrations` (seeded with `web`) and `app_state` hold JSON documents per app and legacy in two scopes: `shared` (any member reads, `advocate` and above writes) and `me` (private to one member). Writes are versioned (`If-Match`, `If-None-Match: *`), a document is at most 64 KiB, and an app holds at most 100 per legacy and owner. The server never interprets a value and no foreign key joins app state to the `kg_*` tables. Documents are in the data export (`apps`) and are removed with the legacy or the account.
- **Contract and SDK.** `contracts/world-v1.openapi.json` is generated from the World routes only (`just world-openapi`), versioned `0.x`, and every operation is marked `x-experimental`. The TypeScript types in `apps/web/src/sdk/world/` are generated from it (`just world-sdk`); CI fails when either is stale. Only that directory may name a `/api/world` path. The SDK moves to `packages/sdk` when a second app needs it.

---

## Deployment Architecture

Production and staging run on **ECS Fargate** with a single small RDS instance. Operations are in [infra/LEAN-RUNTIME.md](../../infra/LEAN-RUNTIME.md); the way back to Kubernetes is in [infra/EKS-RETURN.md](../../infra/EKS-RETURN.md).

### Runtime (ECS on Fargate)

- **Cluster** `mosaic`; services `mosaic-{prod,staging}-core-api` (0.5 vCPU / 1 GB, FARGATE) and `mosaic-{prod,staging}-web` (FARGATE_SPOT).
- **Networking**: tasks run in public subnets with public IPs; there is no NAT gateway. Containers use read-only root filesystems.
- **Edge**: one shared ALB `mosaic-lean-alb` (CDK-owned) with host/path rules. `/api` on the web hosts routes straight to core-api. HSTS is set via the ALB listener attribute. DNS (apex, `frontend.`, `api.`, `backend.`, `stage.`, `stage-api.`) is CDK-managed Route53 alias records (`manageDns` context). `docs.mosaiclife.me` is not deployed.
- **Config**: non-secret runtime env in `infra/config/runtime-env/{prod,staging}.yaml` (read by CDK); secrets from Secrets Manager injected at task start. Image tag per environment in SSM `/mosaiclife/{env}/image-tag`.
- **Staging** runs at desiredCount 0 and is started by deploys or the "Staging Up" workflow (auto-stop after 2 hours via EventBridge Scheduler, nightly backstop, "Staging Down" workflow).

### Infrastructure as code

CDK in `infra/cdk` owns the ECS cluster, ALB, services, task definitions, RDS, DNS, alarms and dashboard. Context in `infra/cdk/cdk.json` selects the runtime (`leanRuntime`, `manageDns`, `dbCopy`, `legacyData`, `eksRoles`). `cdk-deploy.yml` runs `cdk deploy --all` on merges that touch `infra/cdk/**`.

### CI/CD Pipeline

`.github/workflows/build-push.yml` builds and pushes images to ECR, then the `deploy-ecs` job (`.github/scripts/ecs-deploy.sh`):

1. Registers task definitions with the new image.
2. Runs the one-off `migrate` task (Alembic).
3. Updates core-api, then web, and waits for stability.
4. Verifies the PRIMARY deployment and writes the SSM image tag.

Push to `develop` deploys staging; push to `main` deploys production. The repo variables `DEPLOY_TARGET_STAGING` and `DEPLOY_TARGET_PROD` must be `ecs`; any other value falls back to the legacy GitOps tag-bump path.

### Database (RDS)

- Engine: PostgreSQL 16 on `mosaic-lean-db` (`db.t4g.micro`, pgvector), stack `MosaicRdsStack`, deletion protection on, 7-day automated backups.
- Databases `core` (prod, role `mosaic_prod`) and `core_staging` (role `mosaic_staging`).
- App credentials live in Secrets Manager `mosaic/{prod,staging}/rds/credentials`; ECS reads the `url` key as `DB_URL`.
- Migrations run as the `migrate` one-off task during release. Ad-hoc tasks: `aws ecs run-task`; shell access: ECS Exec.
- Aurora and Neptune are deleted (final snapshots kept 90 days).

### AI

core-api calls Amazon Bedrock directly (`AI_LLM_PROVIDER=bedrock`, `AI_EMBEDDING_PROVIDER=bedrock`) through the alias catalog `services/core-api/app/config/bedrock_models.yaml`. LiteLLM is no longer deployed; its Helm chart under `infra/helm/litellm` is kept for reference. The knowledge layer is PostgreSQL (`kg_*` tables); gathering is controlled by `KNOWLEDGE_EXTRACTION_ENABLED` and AI context reads by `GRAPH_AUGMENTATION_ENABLED`. No graph database is running.

### S3 Buckets

**Setup**:
```bash
# Create bucket
aws s3 mb s3://mosaic-life-media-prod

# Enable versioning
aws s3api put-bucket-versioning \
  --bucket mosaic-life-media-prod \
  --versioning-configuration Status=Enabled

# Lifecycle policy (delete untagged after 90 days)
aws s3api put-bucket-lifecycle-configuration \
  --bucket mosaic-life-media-prod \
  --lifecycle-configuration file://lifecycle.json

# CORS for presigned uploads
aws s3api put-bucket-cors \
  --bucket mosaic-life-media-prod \
  --cors-configuration file://cors.json
```

**CORS Config**:
```json
{
  "CORSRules": [
    {
      "AllowedOrigins": ["https://app.mosaiclife.com"],
      "AllowedMethods": ["PUT", "POST", "GET"],
      "AllowedHeaders": ["*"],
      "MaxAgeSeconds": 3000
    }
  ]
}
```

---

## Security

### Authentication Flow

```
1. User clicks "Login with Google"
   ↓
2. Frontend redirects to /auth/google/login
   ↓
3. Backend redirects to Google OAuth consent screen
   ↓
4. User approves, Google redirects to /auth/google/callback
   ↓
5. Backend exchanges code for tokens
   ↓
6. Backend creates/updates user in database
   ↓
7. Backend sets httpOnly cookie with signed session
   ↓
8. Backend redirects to frontend (/app)
   ↓
9. Frontend calls /api/me to get user info
   ↓
10. Frontend stores user in React Query cache
```

### Session Security

**Cookies**:
- `httpOnly=true` - Not accessible via JavaScript
- `secure=true` - HTTPS only
- `sameSite=Lax` - CSRF protection
- Signed with secret key (prevent tampering)
- 7-day expiration

**Session Storage** (for multi-pod support):
```sql
CREATE TABLE sessions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at TIMESTAMPTZ NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_sessions_user ON sessions(user_id);
CREATE INDEX idx_sessions_expires ON sessions(expires_at);
```

### Input Validation

**Backend** (Pydantic):
```python
from pydantic import BaseModel, Field, validator

class StoryCreate(BaseModel):
    legacy_id: str = Field(..., regex=r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    title: str = Field(..., min_length=1, max_length=500)
    content: str = Field(..., min_length=1, max_length=50000)
    visibility: Literal['public', 'private', 'personal']

    @validator('title', 'content')
    def sanitize_text(cls, v):
        # Remove null bytes, control characters
        return v.replace('\x00', '').strip()
```

**Frontend** (DOMPurify):
```typescript
import DOMPurify from 'dompurify';
import { marked } from 'marked';

function renderMarkdown(markdown: string): string {
  const html = marked(markdown);
  return DOMPurify.sanitize(html, {
    ALLOWED_TAGS: ['p', 'br', 'strong', 'em', 'a', 'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'img'],
    ALLOWED_ATTR: ['href', 'src', 'alt', 'title'],
    ALLOW_DATA_ATTR: false
  });
}
```

### Rate Limiting

**Backend Middleware**:
```python
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)

@app.post("/api/stories")
@limiter.limit("10/minute")  # Max 10 stories per minute per IP
async def create_story(...):
    ...

@app.post("/api/chat/stream")
@limiter.limit("100/day")  # Max 100 AI messages per day per IP
async def stream_chat(...):
    ...
```

### File Upload Security

**Validation**:
```python
ALLOWED_CONTENT_TYPES = {
    'image/jpeg', 'image/png', 'image/gif', 'image/webp',
    'video/mp4', 'video/quicktime'
}

MAX_FILE_SIZE = {
    'image/*': 50 * 1024 * 1024,    # 50MB
    'video/*': 500 * 1024 * 1024    # 500MB
}

def validate_upload(filename: str, content_type: str, size_bytes: int):
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(400, f"File type {content_type} not allowed")

    max_size = MAX_FILE_SIZE.get(content_type.split('/')[0] + '/*', 0)
    if size_bytes > max_size:
        raise HTTPException(400, f"File too large (max {max_size} bytes)")

    # Validate extension matches content type
    ext = filename.split('.')[-1].lower()
    type_map = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png', ...}
    if type_map.get(ext) != content_type:
        raise HTTPException(400, "File extension doesn't match content type")
```

### Secrets Management

**Development**: `.env` files used by Docker Compose (never committed)

**Production**: AWS Secrets Manager, injected into ECS tasks at start (`secrets:` map in `infra/config/runtime-env/{env}.yaml`)
- Rotate secrets and restart the service to pick them up
- Audit access logs
- Fine-grained IAM permissions on the task execution role

---

## Observability

### Health Checks

**Backend**:
```python
@app.get("/health")
async def health_check(db: Session = Depends(get_db)):
    try:
        # Check database connectivity
        db.execute(text("SELECT 1"))
        return {"status": "healthy", "database": "connected"}
    except Exception as e:
        return JSONResponse(
            status_code=503,
            content={"status": "unhealthy", "database": "disconnected", "error": str(e)}
        )
```

**Liveness vs Readiness**:
- Liveness: `/health` - Is the process alive?
- Readiness: `/health` - Is the service ready to accept traffic?

### Logging

**Structured JSON**:
```python
import logging
from pythonjsonlogger import jsonlogger

logger = logging.getLogger()
logHandler = logging.StreamHandler()
formatter = jsonlogger.JsonFormatter(
    fmt='%(timestamp)s %(level)s %(name)s %(message)s',
    datefmt='%Y-%m-%dT%H:%M:%S'
)
logHandler.setFormatter(formatter)
logger.addHandler(logHandler)
logger.setLevel(logging.INFO)

# Usage
logger.info("Story created", extra={
    "user_id": user.id,
    "legacy_id": legacy.id,
    "story_id": story.id,
    "request_id": request_id
})
```

**CloudWatch Logs**:
- Log groups: `/mosaic/{env}/{core-api,web,migrate}`
- Retention: 7 days (staging), 30 days (prod)
- Insights queries for debugging

### Metrics

**Basic Metrics** (CloudWatch):
- Request count (by endpoint, status code)
- Response time (p50, p95, p99)
- Error rate
- Database connection pool size

**Not deployed in production** (no Prometheus, Grafana or Jaeger). Dashboard `mosaic-prod` and 9 alarms to SNS topic `mosaic-prod-alerts` cover the basics. Possible future additions:
- Custom business metrics (stories created, legacies created)
- AI usage (messages sent, tokens consumed)

### Error Tracking

**Phase 1**: CloudWatch Logs + Insights
**Phase 2**: Sentry or similar
- Capture exceptions with stack traces
- Group by error type
- Alert on new errors

---

## Performance

### Target Metrics

| Metric | Target | Measurement |
|--------|--------|-------------|
| API p95 latency | <200ms | CloudWatch |
| Database connections | <50 | RDS metrics |
| Frontend FCP | <2s | Lighthouse |
| Frontend TTI | <2.5s | Lighthouse |
| Uptime | >95% (MVP), >99% (later) | Pingdom/UptimeRobot |

### Optimization Strategies

**Backend**:
- Use database connection pooling (SQLAlchemy default)
- Add indexes for common queries
- Cache static data (e.g., user roles) in memory
- Async I/O for S3, external APIs

**Frontend**:
- Code splitting by route
- Lazy load images
- Bundle size <300KB gzipped
- Use React.memo for expensive components

**Database**:
- Indexes on foreign keys and common filters
- Analyze query plans for slow queries
- Connection pooling (max 20 connections per pod)

---

## Cost Estimate

Production moved from EKS to ECS Fargate on 2026-11-28 ([ADR 0002](../adr/0002-lean-ecs-runtime-with-eks-return-path.md)). Staging scales to zero outside deploys and test sessions.

| Component | Before (EKS) | Target (ECS, lean) |
|-----------|--------------|--------------------|
| Kubernetes control plane | ~$360 (1.33 in extended support) | $0 (ECS has no control-plane fee) |
| Compute | Worker nodes (Karpenter) | Fargate: prod core-api 0.5 vCPU / 1 GB always on, prod web on Fargate Spot, staging on demand |
| Database | Aurora PostgreSQL | RDS PostgreSQL 16 `db.t4g.micro` (pgvector, 7-day backups) |
| Graph database | Neptune (idle) | Retired |
| LLM proxy | LiteLLM + its database | Direct Bedrock calls |
| NAT gateway | Yes | None (tasks in public subnets) |
| Load balancer | ALB per ingress | One shared ALB |
| **Total** | **~$780/month** | **~$75-90/month (target)** |
| **Measured** | | **To be recorded** (task 14.3, 7 days after cutover) |

Fixed small items (S3, Route53, ECR, CloudWatch logs and alarms, Bedrock usage) are unchanged in kind and are included in both totals.

**Cost optimization tips**:
- Keep staging at zero when idle (the "Staging Up" workflow auto-stops after 2 hours; nightly backstop at 03:00 UTC)
- Delete old ECR images
- Revisit Savings Plans or reserved RDS only after the measured bill is stable

---

## Testing Strategy

### Backend Tests

**Unit Tests** (pytest):
```python
# tests/test_stories.py
def test_create_story_requires_membership(db, user, legacy):
    # User not a member
    with pytest.raises(HTTPException) as exc:
        service.create_story(db, user.id, StoryCreate(
            legacy_id=legacy.id,
            title="Test",
            content="Content",
            visibility="private"
        ))
    assert exc.value.status_code == 403
```

**Integration Tests** (pytest + TestClient):
```python
from fastapi.testclient import TestClient

def test_create_legacy_flow(client: TestClient, auth_headers):
    # Create legacy
    response = client.post("/api/legacies", json={
        "name": "Jane Doe",
        "birth_date": "1950-01-01",
        "death_date": "2024-01-01"
    }, headers=auth_headers)
    assert response.status_code == 201
    legacy_id = response.json()["id"]

    # Create story
    response = client.post("/api/stories", json={
        "legacy_id": legacy_id,
        "title": "Childhood Memory",
        "content": "She loved gardening...",
        "visibility": "private"
    }, headers=auth_headers)
    assert response.status_code == 201
```

**Coverage Target**: >80%

### Frontend Tests

**Unit Tests** (Vitest):
```typescript
import { render, screen } from '@testing-library/react';
import { StoryCard } from './StoryCard';

test('renders story title and content', () => {
  const story = {
    id: '123',
    title: 'Test Story',
    content: '# Heading\n\nContent',
    author_name: 'John Doe',
    created_at: '2025-01-01T00:00:00Z',
    visibility: 'private'
  };

  render(<StoryCard story={story} />);
  expect(screen.getByText('Test Story')).toBeInTheDocument();
  expect(screen.getByText('John Doe')).toBeInTheDocument();
});
```

**E2E Tests** (Playwright):
```typescript
import { test, expect } from '@playwright/test';

test('create legacy and write story', async ({ page }) => {
  // Login (mock OAuth for E2E)
  await page.goto('/');
  await page.click('text=Login with Google');

  // Create legacy
  await page.click('text=Create Legacy');
  await page.fill('input[name="name"]', 'Jane Doe');
  await page.fill('input[name="birth_date"]', '1950-01-01');
  await page.click('button:has-text("Create")');

  // Verify legacy appears
  await expect(page.locator('text=Jane Doe')).toBeVisible();

  // Write story
  await page.click('text=Jane Doe');
  await page.click('text=Write Story');
  await page.fill('input[name="title"]', 'First Memory');
  await page.fill('textarea[name="content"]', 'She loved gardening...');
  await page.click('button:has-text("Save")');

  // Verify story saved
  await expect(page.locator('text=First Memory')).toBeVisible();
});
```

---

## Migration Path

### When to Add Complex Features

**OpenSearch** (Full-text + Semantic Search)
- **Trigger**: Users request search across story content, or "find similar stories"
- **Effort**: 2-3 weeks
- **Cost**: +$150/month (managed service)
- **Migration**:
  1. Deploy OpenSearch cluster
  2. Create indexing pipeline (background worker reads stories from Postgres, indexes to OpenSearch)
  3. Add `/api/search/advanced` endpoint (queries OpenSearch)
  4. Add vector embeddings for semantic search (call OpenAI embeddings API)
  5. Keep simple name search in Postgres as fallback

**Graph database** (Graph Relationships; Neptune was retired, Neo4j is the original option)
- **Trigger**: Need complex traversals like "show all stories mentioning person X across legacies"
- **Effort**: 6-8 weeks
- **Cost**: +$120/month (self-hosted on EC2)
- **Migration**:
  1. Deploy Neo4j cluster
  2. Create projection pipeline (Postgres → Neo4j via events or batch job)
  3. Add graph query endpoints (`/api/graph/traverse`)
  4. Update frontend to visualize relationships (D3.js or similar)

**Return to EKS** (Kubernetes)
- **Trigger**: Need for many services, sidecars, or Kubernetes-native tooling that ECS does not justify
- **Effort**: A few hours plus DNS propagation
- **Migration**: Follow [infra/EKS-RETURN.md](../../infra/EKS-RETURN.md). The Helm charts in `infra/helm/` and the `mosaic-stories/gitops` repo are kept dormant for this; images, env contract and RDS stay the same.

**Microservices** (Service Decomposition)
- **Trigger**: Team grows >3 developers, or specific services need independent scaling
- **Effort**: 4-6 weeks per extracted service
- **Cost**: +$100-200/month (additional pods, message queue)
- **Migration**:
  1. Extract Media Service first (independent scaling, heavy processing)
  2. Add SNS/SQS for async events
  3. Refactor Core API to publish events on story create/update
  4. Extract Search Indexer (consumes events, updates OpenSearch)
  5. Extract Stories Service if needed

**Module Federation** (Plugin System)
- **Trigger**: Third-party developers want to extend platform
- **Effort**: 8-12 weeks
- **Cost**: +$50/month (plugin hosting)
- **Migration**:
  1. Refactor frontend build to support Module Federation
  2. Create Plugin SDK (TypeScript + Python)
  3. Build plugin registry and approval workflow
  4. Deploy proof-of-concept plugin
  5. Document plugin development guide

**Key Principle**: All migrations are **additive**, not disruptive. Existing functionality continues working while new capabilities are added.

---

## Development Workflow

### Local Development

**Prerequisites**:
- Docker Desktop
- Python 3.15.2
- nvm with Node.js 26.14.0 active from the repo root
- pnpm 9+

**Start Services**:
```bash
# Clone repo
git clone https://github.com/mosaic-stories/mosaic-life
cd mosaic-life

# Start backend + postgres
cd infra/compose
docker compose up -d postgres core-api

# Run migrations
docker compose exec core-api alembic upgrade head

# Start frontend (separate terminal)
cd apps/web
pnpm install
pnpm dev
```

**Access**:
- Frontend: http://localhost:5173
- Backend API: http://localhost:8080
- API Docs: http://localhost:8080/docs
- Postgres: localhost:15432

### Code Organization

```
/apps/mosaic-life/
├── apps/
│   └── web/                    # Frontend React app
│       ├── src/
│       │   ├── components/     # Shared UI components
│       │   ├── pages/          # Route pages
│       │   ├── lib/            # Utilities (auth, API client)
│       │   └── App.tsx
│       ├── package.json
│       └── vite.config.ts
├── services/
│   └── core-api/               # Backend FastAPI app
│       ├── app/
│       │   ├── auth/           # Google OAuth handlers
│       │   ├── legacies/       # Legacy CRUD
│       │   ├── stories/        # Story CRUD
│       │   ├── media/          # S3 upload handlers
│       │   ├── models/         # SQLAlchemy models
│       │   └── main.py
│       ├── alembic/            # Database migrations
│       ├── tests/
│       └── pyproject.toml
├── infra/
│   ├── helm/                   # Kubernetes Helm charts
│   │   └── mosaic-life/
│   └── compose/                # Local Docker Compose
│       └── docker-compose.yml
└── docs/
    ├── architecture/
    │   ├── MVP-SIMPLIFIED-ARCHITECTURE.md  (this file)
    │   └── target/             # Future complex architecture (archived)
    └── ops/
        ├── (deployment: see infra/DEPLOYMENT.md)
        └── RUNBOOK.md
```

---

## FAQ

### Why not use Next.js for the frontend?

**Answer**: Next.js is excellent for marketing sites (SEO, SSR), but our app is a **private authenticated SPA** where SEO doesn't matter. Vite is simpler, faster to develop with, and produces smaller bundles. We may use Next.js for a separate marketing site later.

### Why not use Cognito instead of Google OAuth?

**Answer**: Cognito charges per MAU (monthly active user) and adds operational complexity. Google OAuth is free, users already have accounts, and it's simpler to integrate. We can add Cognito later if we need multi-provider auth or enterprise SSO.

### Why PostgreSQL instead of DynamoDB?

**Answer**: PostgreSQL handles relational data (users → legacies → stories) more naturally than DynamoDB's key-value model. We'd need complex secondary indexes in DynamoDB, and it's harder to query. Postgres is also easier to understand and debug.

### Won't a monolithic backend become a bottleneck?

**Answer**: Not at MVP scale. A single FastAPI app can handle 10,000s of requests/second. We can horizontal scale (add Fargate tasks) cheaply. Microservices add complexity (network calls, debugging, consistency) that we don't need until we have >100k users or >5 developers.

### How do we handle database migrations in production?

**Answer**: The release workflow runs the one-off `migrate` ECS task (`alembic upgrade head`) before updating services, and aborts the deploy if it fails. Use forward-compatible migrations (add columns as nullable, backfill later).

### What if S3 costs explode?

**Answer**: Set per-user storage limits (e.g., 100MB free, $1/month for 1GB). Use lifecycle policies to delete untagged media after 90 days. Monitor costs via CloudWatch billing alerts. Consider CloudFront CDN for frequent access (reduces S3 GET costs).

### How do we prevent spam or abuse?

**Answer**: Rate limiting (10 stories/minute, 100 AI messages/day). Email verification for new accounts. Manual review of first few stories per user. Add CAPTCHA if needed. Block disposable email domains.

### Can users export their data?

**Answer**: Yes! Add `/api/export` endpoint that returns all user's stories as Markdown ZIP. This is important for data portability and user trust. Implement in Phase 2.

---

## Conclusion

This architecture is **intentionally simple** to enable rapid delivery while preserving the core value: helping families preserve stories. We've deferred complexity (microservices, graph databases, search engines, plugin systems) until we have proven user demand.

**Key Decisions**:
- ✅ Postgres for all data (no distributed systems)
- ✅ Direct integrations (no middleware)
- ✅ Separate backend/frontend (as requested)
- ✅ Google OAuth (free, simple)
- ✅ S3 for media (industry standard)
- ✅ Deploy to ECS Fargate (moved from EKS 2026-11-28)

**Target**: Production deployment in **3 weeks**, full-featured MVP in **9 weeks**, cost <$350/month.

**Philosophy**: Build the simplest thing that works. Add complexity only when it's the cheaper solution at scale.

---

## References

- [MVP Execution Plan](../project/MVP-SIMPLIFIED-EXECUTION-PLAN.md)
- [Project Assessment](../project/PROJECT-ASSESSMENT.md)
- [Database Schema Migrations](../../services/core-api/alembic/)
- [API Documentation](http://localhost:8080/docs) (local dev)
- [Deployment Guide](../../infra/DEPLOYMENT.md)
- [Archived Target Architecture](./target/CORE-BACKEND-ARCHITECTURE.md)

---

**Document Version**: 1.0
**Last Updated**: January 2025
**Next Review**: After Phase 1 completion (Week 3)
