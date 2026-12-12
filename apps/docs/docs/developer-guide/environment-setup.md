# Developer Environment Setup

This comprehensive guide covers everything you need to set up a complete development environment for the Mosaic Life platform, including multi-system configuration, AWS authentication, ECS access, and CI/CD workflows.

## Architecture Overview

Day-to-day development runs entirely in Docker Compose. Production and staging run on ECS Fargate (cluster `mosaic`) with RDS PostgreSQL; code reaches them through GitHub Actions (`develop` deploys staging, `main` deploys production). See [infra/DEPLOYMENT.md](https://github.com/mosaic-stories/mosaic-life/blob/main/infra/DEPLOYMENT.md) for details.

```mermaid
graph LR
    Dev["Developer: VS Code + Docker Compose"] -->|PR / push| GH["GitHub Actions"]
    GH -->|build, scan, sign| ECR["ECR"]
    GH -->|deploy-ecs: migrate, update services| ECS["ECS Fargate (staging, prod)"]
    ECS --> RDS[("RDS PostgreSQL")]
    ECS --> Bedrock["Amazon Bedrock"]
```

### Repository Structure

Clone the following repositories under `/apps`:

| Repository | Local Path | Purpose |
|------------|------------|---------|
| [mosaic-stories/mosaic-life](https://github.com/mosaic-stories/mosaic-life) | `/apps/mosaic-life` | Main application (web, API, docs, CDK) |
| [mosaic-stories/infrastructure](https://github.com/mosaic-stories/infrastructure) | `/apps/mosaic-life-infrastructure` | AWS foundation (VPC, GitHub OIDC roles) |

The `mosaic-stories/gitops` repository is dormant (kept for a possible return to EKS) and is not needed for development.

## System Requirements

### Linux Development Server (Ubuntu)

This is your primary development environment, accessed via VS Code SSH Remote.

#### Required Tools

| Tool | Installation | Purpose |
|------|--------------|---------|
| Docker | `sudo apt install docker.io` | Container runtime |
| Docker Compose | `sudo apt install docker-compose-plugin` | Local orchestration |
| AWS CLI v2 | [AWS CLI Install Guide](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) | AWS authentication |
| GitHub CLI | `sudo apt install gh` | GitHub operations |
| Git | `sudo apt install git` | Version control |
| just | `cargo install just` or [Pre-built binaries](https://github.com/casey/just/releases) | Task runner |
| nvm | [nvm-sh/nvm](https://github.com/nvm-sh/nvm) | Local Node.js version management |
| Node.js 26.14.0 | `nvm install && nvm use` from the repository root | Frontend and docs development |
| Python 3.15.2 | `uv python install` from the repository root | Backend and docs development |
| uv | `curl -LsSf https://astral.sh/uv/install.sh \| sh` | Python package manager |
| jq | `sudo apt install jq` | JSON processing |
| yq | `sudo snap install yq` | YAML processing |
| ripgrep | `sudo apt install ripgrep` | Fast search |

#### Docker Post-Installation

```bash
# Add your user to the docker group
sudo usermod -aG docker $USER

# Log out and back in, then verify
docker run hello-world
```

### Windows Desktop

This is your IDE and browser access point.

#### Required Tools

| Tool | Installation | Purpose |
|------|--------------|---------|
| VS Code | [Download](https://code.visualstudio.com/) | IDE |
| VS Code Remote - SSH | Extension marketplace | Connect to Linux server |
| AWS CLI v2 | [MSI Installer](https://awscli.amazonaws.com/AWSCLIV2.msi) | AWS SSO authentication |
| Git | [Git for Windows](https://git-scm.com/download/win) | Version control |

#### VS Code Extensions (Recommended)

- Remote - SSH
- Docker
- GitLens
- Python
- ESLint
- Prettier
- YAML

## Repository Setup

### Clone Repositories (Linux)

```bash
# Create apps directory
mkdir -p /apps
cd /apps

# Clone main application
git clone https://github.com/mosaic-stories/mosaic-life.git
cd mosaic-life
git checkout develop  # Development branch
nvm install
nvm use
cd ..

# Clone infrastructure
git clone https://github.com/mosaic-stories/infrastructure.git mosaic-life-infrastructure
cd mosaic-life-infrastructure
git checkout main
cd ..

```

### GitHub CLI Authentication

```bash
# Authenticate with GitHub
gh auth login

# Select:
# - GitHub.com
# - HTTPS
# - Login with a web browser

# Verify authentication
gh auth status
```

## AWS Authentication

### AWS SSO Setup (Recommended for Windows)

On your Windows desktop, configure AWS SSO for automatic credential refresh:

```powershell
# Configure SSO profile
aws configure sso
# SSO session name: mosaiclife
# SSO start URL: https://d-9067ae6582.awsapps.com/start
# SSO region: us-east-1
# SSO registration scopes: sso:account:access

# Login (opens browser)
aws sso login --profile mosaiclife

# Set as default
$env:AWS_PROFILE = "mosaiclife"
```

### Manual Credentials (Linux)

For the Linux development server, manually update credentials from AWS SSO portal:

1. Open browser: [https://d-9067ae6582.awsapps.com/start/#/?tab=accounts](https://d-9067ae6582.awsapps.com/start/#/?tab=accounts)
2. Select **MosaicLife** account
3. Click **Access Keys** next to **AdministratorAccess**
4. Copy the credentials

```bash
# Update credentials file
aws configure

# When prompted:
# AWS Access Key ID: <paste from SSO portal>
# AWS Secret Access Key: <paste from SSO portal>
# Default region name: us-east-1
# Default output format: json

# For session token (temporary credentials)
nano ~/.aws/credentials
# Add under [default]:
# aws_session_token = <paste session token>
```

Alternatively, use the quick export method:

```bash
# Copy the "Option 1: Set AWS environment variables" from SSO portal
export AWS_ACCESS_KEY_ID="..."
export AWS_SECRET_ACCESS_KEY="..."
export AWS_SESSION_TOKEN="..."
```

!!! warning "Session Expiration"
    AWS SSO credentials expire after 12 hours. You'll need to refresh them at the start of each coding session.

### Verify AWS Access

```bash
# Check identity
aws sts get-caller-identity

# Expected output:
# {
#     "UserId": "...",
#     "Account": "033691785857",
#     "Arn": "arn:aws:sts::033691785857:assumed-role/AWSReservedSSO_AdministratorAccess_..."
# }
```

## ECS Access

Production and staging are inspected with the AWS CLI and `just` shortcuts (read-only except ECS Exec). ECS Exec needs the AWS `session-manager-plugin`.

```bash
cd /apps/mosaic-life

just ecs-status prod          # running/desired count, task definition, rollout state
just ecs-logs prod core-api   # tail CloudWatch logs (core-api | web | migrate)
just ecs-exec prod            # shell in the running core-api task
just staging-up               # scale staging up (auto-stops after 2 h)
just staging-down
```

See [LEAN-RUNTIME.md](https://github.com/mosaic-stories/mosaic-life/blob/main/infra/LEAN-RUNTIME.md) for alarms, one-off tasks and restores.

## Local Development

### Quick Start

```bash
cd /apps/mosaic-life

# Start the Docker Compose stack
just start

# Run database migrations
cd services/core-api && uv run alembic upgrade head
```

### Service URLs

| Service | URL | Purpose |
|---------|-----|---------|
| Frontend (dev) | http://localhost:5173 | Vite dev server with HMR |
| Backend API | http://localhost:8080 | FastAPI backend |
| PostgreSQL | localhost:15432 | Database (user: postgres, db: core) |
| Documentation | http://localhost:8000 | MkDocs (with `--profile docs`) |
| Jaeger | http://localhost:16686 | Distributed tracing |
| OpenSearch | http://localhost:9200 | Search engine |

### Development Workflows

=== "Frontend Only"

    ```bash
    cd /apps/mosaic-life/apps/web
    npm install
    npm run dev
    ```

=== "Backend Only"

    ```bash
    cd /apps/mosaic-life/services/core-api
    uv sync
    uv run alembic upgrade head
    uv run python -m app.main
    ```

=== "Full Stack"

    ```bash
    cd /apps/mosaic-life
    just start      # Start all services
    just dev-logs   # Tail logs
    ```

=== "Documentation"

    ```bash
    cd /apps/mosaic-life
    just docs-serve   # Serve locally at :8000
    ```

### Database Operations

```bash
cd /apps/mosaic-life

# Access PostgreSQL shell
just db-shell

# Or directly:
docker compose -f infra/compose/docker-compose.yml exec postgres psql -U postgres -d core

# Run migrations
just db-migrate

# Create new migration
cd services/core-api
uv run alembic revision --autogenerate -m "add_new_table"
```

## CI/CD Workflow

### Branch Strategy

| Branch | Environment | Domain | Auto-Deploy |
|--------|-------------|--------|-------------|
| `develop` | Staging (scales to zero when idle) | stage.mosaiclife.me | Yes |
| `main` | Production | mosaiclife.me | Yes |

### Deployment Flow

1. Push or merge to `develop` or `main`; `ci.yml` runs and `build-push.yml` builds, scans and signs the images.
2. The `deploy-ecs` job runs `.github/scripts/ecs-deploy.sh`: it registers new task definitions, runs the `migrate` task (Alembic), updates core-api then web, and waits for stability.
3. Infrastructure changes under `infra/cdk/**` are deployed by `cdk-deploy.yml`.

### Monitoring CI/CD

```bash
gh run list --limit 5
gh run watch
just ecs-status staging
just ecs-logs staging migrate
```

If a rollout fails, the ECS circuit breaker rolls it back automatically; a failed migration stops the release before any service changes.

## Environment Domains

| Environment | Web | API |
|-------------|-----|-----|
| Production | https://mosaiclife.me | https://api.mosaiclife.me |
| Staging | https://stage.mosaiclife.me | https://stage-api.mosaiclife.me |

The documentation site is not deployed (`docs.mosaiclife.me` does not exist); serve it locally with `just docs-serve`. Preview environments no longer exist.

## Code Quality & Validation

### Before Committing

```bash
cd /apps/mosaic-life

# Validate everything
just validate-all

# Or separately:
just validate-backend    # Ruff + MyPy
just validate-frontend   # ESLint + TypeScript

# Auto-fix issues
just lint-fix-backend
```

### Backend Validation

```bash
cd /apps/mosaic-life/services/core-api

# Linting
uv run ruff check .

# Type checking
uv run mypy app

# Format check
uv run ruff format --check .

# Auto-fix
uv run ruff check --fix .
uv run ruff format .
```

### Frontend Validation

```bash
cd /apps/mosaic-life/apps/web

# Lint
npm run lint

# Type check
npm run typecheck

# Test
npm run test
```

## Typical Development Session

### Start of Session

```bash
# 1. Refresh AWS credentials (from browser SSO portal)
# Navigate to: https://d-9067ae6582.awsapps.com/start/#/?tab=accounts
# Copy credentials and update ~/.aws/credentials

# 2. Verify AWS access
aws sts get-caller-identity

# 3. Start local development stack
just start

# 4. Pull latest changes
git pull origin develop
```

### During Development

```bash
# Make changes...

# Validate before commit
just validate-all

# Commit with conventional format
git add .
git commit -m "feat: add user profile editing"

# Push to trigger CI/CD
git push origin develop
```

### Monitoring Deployment

```bash
# Watch GitHub Actions
gh run watch

# Verify the rollout
just ecs-status staging
just ecs-logs staging core-api
```

### End of Session

```bash
# Stop local services
just stop

# Or keep running for background testing
```

## Quick Reference

### Just Commands

| Command | Description |
|---------|-------------|
| `just start` / `just stop` / `just down` | Start, stop or tear down the local Docker Compose stack |
| `just dev-logs [service]` | Tail local logs |
| `just dev` / `just dev-backend` | Vite dev server / backend services only |
| `just validate-all` | Run all validations |
| `just ecs-status [env]` | ECS service status |
| `just ecs-logs [env] [svc]` | Tail CloudWatch logs |
| `just ecs-exec [env]` | Shell in the core-api task |
| `just staging-up` / `just staging-down` | Scale staging |

## Troubleshooting

### AWS Credentials Expired

```bash
# Error: ExpiredToken
# Solution: Refresh from SSO portal
# https://d-9067ae6582.awsapps.com/start/#/?tab=accounts
```

### ECS Exec Fails

```bash
# Error: SessionManagerPlugin is not found / TargetNotConnected
# Solution: install the session-manager-plugin; make sure the task is running (just ecs-status)
```

### Docker Compose Issues

```bash
# Reset everything
docker compose -f infra/compose/docker-compose.yml down
docker volume prune -f
docker compose -f infra/compose/docker-compose.yml up -d
```

### Database Migration Conflicts

```bash
cd /apps/mosaic-life/services/core-api

# Check current revision
uv run alembic current

# View history
uv run alembic history

# Rollback one step
uv run alembic downgrade -1

# Reset to base
uv run alembic downgrade base
uv run alembic upgrade head
```

## Related Documentation

- [Local Development Setup](local-setup.md) - Basic local setup
- [Architecture Overview](architecture.md) - System architecture
- [Contributing Guide](contributing.md) - Contribution guidelines
- [API Reference](../api/overview.md) - API documentation

## Self-hosting recording capture

Install ffmpeg and ffprobe in the API image and enable the jobs worker with `JOBS_WORKER_ENABLED=true`. With local storage, persist the media directory and proxy `/media/` to the API with an upload limit large enough for an 8 MiB part. With S3, allow browser PUTs and expose ETag in bucket CORS. Set a seven-day lifecycle rule to abort unfinished multipart uploads.

| Setting | Default | Purpose |
| --- | --- | --- |
| `MAX_IMAGE_UPLOAD_BYTES` | 10485760 | Image size limit |
| `MAX_AUDIO_UPLOAD_BYTES` | 524288000 | Recording size limit |
| `MAX_AUDIO_SECONDS` | 7200 | Recording duration limit |
| `TRANSCRIPTION_PROVIDER` | `none` | Keep audio without sending it for transcription. Choose `whisper` or `transcribe` to generate transcripts. |
| `TRANSCRIPTION_WHISPER_BASE_URL` | `http://speech:8000` | Server root. Use a trusted HTTPS endpoint outside the local Compose network. |
| `TRANSCRIPTION_WHISPER_MODEL` | `Systran/faster-whisper-tiny` | Installed speech model |
| `TRANSCRIPTION_WHISPER_API_KEY` | Unset | Optional bearer credential supplied through a secret store |

For local use, run the Compose `speech` profile with `TRANSCRIPTION_PROVIDER=whisper` and install the model on the service. The endpoint must return timed segments for `verbose_json`. Recordings are sent in ten-minute MP3 chunks.

Amazon Transcribe requires S3 storage in the same region. The API uses synchronous recognition for up to an hour and batch jobs for longer recordings. Review provider costs and privacy settings before switching it on. Tidying sends transcript text to the configured language model. The source transcript is preserved separately.
