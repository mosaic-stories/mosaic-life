# CI/CD Stack

How Mosaic Life code gets built, checked and released. Production and staging run on ECS Fargate; the full deployment guide is [infra/DEPLOYMENT.md](../infra/DEPLOYMENT.md) and operations are in [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md). Workflow details: [.github/workflows/README.md](../.github/workflows/README.md).

---

## CI Platform: GitHub Actions
- **Repositories:** Use GitHub Issues, Projects, and Pull Requests; link an issue to every PR and use Conventional Commit titles.
- **`ci.yml`:** frontend lint/type-check/tests/build, backend ruff/mypy/pytest, Gitleaks and dependency scanning, API contract tests. Required for merge.
- **`e2e-tests.yml`:** Playwright, accessibility and performance tests on PRs, pushes and nightly.
- **Secrets & credentials:** No static AWS secrets. GitHub OIDC assumes per-purpose IAM roles (`github-actions-ecr-push`, `github-actions-ecs-deploy`, `github-actions-cdk-deploy`); the OIDC provider and roles are managed in the infrastructure repository and CDK.
- **Runners & caching:** GitHub-hosted runners with pnpm and uv caching.

## Artifacts
- **Containers:** `build-push.yml` builds the web and core-api images, pushes them to ECR, generates an SBOM (Syft), scans with Grype, and signs with Cosign (keyless, GitHub OIDC).
- **Helm charts** under `infra/helm/` are kept dormant for an EKS return ([infra/EKS-RETURN.md](../infra/EKS-RETURN.md)); `ci.yml` still runs `helm template` on them.

## Delivery Flow
1. Developer opens a PR linked to a GitHub Issue; `ci.yml` and `e2e-tests.yml` run.
2. On merge to `develop`, `build-push.yml` builds and signs images, then `deploy-ecs` (`.github/scripts/ecs-deploy.sh`) registers task definitions, runs the `migrate` task (Alembic), updates core-api then web and waits for stability. Staging scales up for the deploy and auto-stops after 2 h.
3. On merge to `main`, the same job deploys production.
4. Each target is enabled by the repo variables `DEPLOY_TARGET_STAGING` / `DEPLOY_TARGET_PROD` (both `ecs`).
5. Infrastructure changes under `infra/cdk/**` are deployed by `cdk-deploy.yml` (`cdk deploy --all`) on merge to `main`/`develop`.

Rollback: ECS circuit breakers roll a failing rollout back automatically; see [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md#release-flow) for redeploying an earlier tag.

## Observability & Compliance
- **Runtime telemetry:** CloudWatch Logs (`/mosaic/{prod,staging}/{core-api,web,migrate}`), dashboard `mosaic-prod`, nine production alarms to SNS `mosaic-prod-alerts`. There is no Prometheus, Grafana or Jaeger in production (they remain in local compose).
- **Audit:** Branch protections (reviews, required checks); GitHub Actions logs; signed images.
- **Quick checks:** `just ecs-status`, `just ecs-logs`, `just ecs-exec`.

## DNS & Certificates
- Route53 alias records are CDK-managed (`manageDns`); the ALB uses an ACM certificate. See [infra/DEPLOYMENT.md](../infra/DEPLOYMENT.md).

## Validation Checklist
- [ ] Workflows are versioned and required for PR merge.
- [ ] OIDC roles configured; no long-lived AWS credentials in repo or secrets.
- [ ] Images published with SBOMs and Cosign signatures.
- [ ] `DEPLOY_TARGET_STAGING` and `DEPLOY_TARGET_PROD` are `ecs` (`gh variable list`).
- [ ] After a release: services at desired count with rollout `COMPLETED`, `/healthz` OK, no `mosaic-prod-*` alarm in ALARM.

---

## Reference
- [infra/DEPLOYMENT.md](../infra/DEPLOYMENT.md), [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md), [ADR 0002](adr/0002-lean-ecs-runtime-with-eks-return-path.md)
- Archived EKS/ArgoCD-era CI/CD docs: [archive/eks-era/cicd/](archive/eks-era/cicd/README.md)
