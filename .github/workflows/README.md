# GitHub Actions Workflows

CI/CD workflows for the Mosaic Life platform. Production and staging run on ECS Fargate; the release path is described in [infra/DEPLOYMENT.md](../../infra/DEPLOYMENT.md) and operations in [infra/LEAN-RUNTIME.md](../../infra/LEAN-RUNTIME.md).

## Workflows

| Workflow | File | Triggers | Purpose |
|----------|------|----------|---------|
| CI | `ci.yml` | PRs and pushes to main/develop, manual | Frontend lint/type/test/build, backend lint/type/test, Gitleaks and dependency scanning, API contract tests, `helm template` check of the dormant chart |
| Build and Push | `build-push.yml` | Pushes to main/develop, `v*` tags, PRs to main (build only), manual | Builds web and core-api images, pushes to ECR, SBOM + Grype scan, signs with Cosign, then deploys (below) |
| CDK Deploy | `cdk-deploy.yml` | Pushes to main/develop touching `infra/cdk/**` or `infra/config/runtime-env/**`, manual | Runs `cdk deploy --all` (merging infrastructure changes deploys them) |
| Staging Up | `staging-up.yml` | Manual | Scales staging to 1 task per service with a 2 h auto-stop |
| Staging Down | `staging-down.yml` | Manual | Scales staging to zero |
| E2E Tests | `e2e-tests.yml` | PRs, pushes, nightly 02:00 UTC, manual | Playwright, accessibility (axe-core) and performance (K6, Lighthouse) tests |
| Documentation | `docs.yml` | Pushes/PRs touching docs or API/web sources, releases, manual | Builds the MkDocs site and its image. The docs site is not deployed to AWS (`docs.mosaiclife.me` does not exist) |

## Release flow

`build-push.yml` job `deploy-ecs` runs `.github/scripts/ecs-deploy.sh`: it registers new task definitions, runs the `migrate` task (Alembic), updates core-api then web and waits for stability. `develop` deploys staging, `main` deploys production. Each target is gated by the repository variables `DEPLOY_TARGET_STAGING` / `DEPLOY_TARGET_PROD` (both `ecs`). When a variable is not `ecs`, the legacy `update-image-tags` job (GitOps tag bump for the dormant EKS path, see [infra/EKS-RETURN.md](../../infra/EKS-RETURN.md)) runs instead.

```mermaid
graph LR
    PR[Pull Request] --> CI[ci.yml]
    PR --> E2E[e2e-tests.yml]
    Push[Push to develop/main] --> CI
    Push --> Build[build-push.yml: build, scan, sign]
    Build --> Deploy[deploy-ecs: migrate, core-api, web]
    Push -->|infra/cdk changes| CDK[cdk-deploy.yml]
```

## AWS authentication

No static AWS secrets: workflows assume IAM roles through GitHub OIDC. The roles are managed in the [infrastructure repository](https://github.com/mosaic-stories/infrastructure) and the CDK stacks:

- `github-actions-ecr-push`: push images to ECR (build jobs)
- `github-actions-ecs-deploy`: deploy to ECS (`deploy-ecs`, staging up/down); trust is limited to the `main` and `develop` branches
- `github-actions-cdk-deploy`: `cdk deploy`

`GITOPS_PAT` is only used by the legacy GitOps jobs.

## Monitoring workflows

```bash
gh run list --limit 10
gh run view <run-id> --log
gh run rerun <run-id> --failed
gh workflow run staging-up.yml --ref develop     # or: just staging-up
```

## Troubleshooting

- **Cannot assume the IAM role** (`sts:AssumeRoleWithWebIdentity`): check the trust policy: `aws iam get-role --role-name github-actions-ecs-deploy --query 'Role.AssumeRolePolicyDocument'`. Deploy jobs must run on `main` or `develop`.
- **ECR push denied:** `aws ecr describe-repositories` and check the `github-actions-ecr-push` role policy.
- **Release stopped at migrate:** read `/mosaic/{env}/migrate` (`aws logs tail /mosaic/prod/migrate --since 1h`); the running services are untouched.
- **Rollout failed:** the ECS circuit breaker rolls back automatically; see [infra/LEAN-RUNTIME.md](../../infra/LEAN-RUNTIME.md#release-flow).

## Adding a workflow

1. Create the file in `.github/workflows/`, with minimal `permissions`.
2. Use OIDC for AWS access; never commit credentials.
3. Test with `workflow_dispatch` first and document it in this README.

## Related documentation

- [Deployment guide](../../infra/DEPLOYMENT.md)
- [Lean runtime operations](../../infra/LEAN-RUNTIME.md)
- [CI/CD overview](../../docs/CICD.md)
- [Coding standards](../../docs/developer/CODING-STANDARDS.md)
