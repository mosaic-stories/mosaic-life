# Mosaic Life - AWS Deployment Guide

Mosaic Life runs on **ECS Fargate** with one small RDS PostgreSQL instance (moved from EKS on 2026-11-28; see [ADR 0002](../docs/adr/0002-lean-ecs-runtime-with-eks-return-path.md)). This guide covers how code and infrastructure reach production. Day-to-day operations (alarms, ECS Exec, one-off tasks, restores, staging up/down) are in [LEAN-RUNTIME.md](LEAN-RUNTIME.md). Going back to Kubernetes is in [EKS-RETURN.md](EKS-RETURN.md).

## Architecture Overview

- **Domain**: `mosaiclife.me` (apex, `frontend.`, `api.`, `backend.`), staging at `stage.` and `stage-api.`. DNS is CDK-managed Route53 alias records (`manageDns` context). `docs.mosaiclife.me` is not deployed.
- **Edge**: one shared ALB `mosaic-lean-alb` with host/path rules; `/api` on the web hosts routes straight to core-api; HSTS via the listener attribute; ACM certificate.
- **Compute**: ECS cluster `mosaic`; services `mosaic-{prod,staging}-core-api` (FARGATE, 0.5 vCPU / 1 GB) and `mosaic-{prod,staging}-web` (FARGATE_SPOT). Tasks run in public subnets with public IPs (no NAT gateway) and read-only root filesystems.
- **Database**: RDS PostgreSQL 16 `mosaic-lean-db` (`MosaicRdsStack`) with databases `core` and `core_staging`. App credentials in Secrets Manager `mosaic/{prod,staging}/rds/credentials`.
- **AI**: direct Amazon Bedrock calls from core-api (alias catalog `services/core-api/app/config/bedrock_models.yaml`).
- **Auth**: Google OAuth in production (no Cognito).
- **Storage / registry**: S3 for media, ECR for images.
- **Config**: non-secret env in `infra/config/runtime-env/{prod,staging}.yaml`; image tag per environment in SSM `/mosaiclife/{env}/image-tag`.

## Prerequisites

- AWS CLI v2 with credentials for the Mosaic account, plus the `session-manager-plugin` for ECS Exec
- `gh` CLI, Node.js (for CDK), `just`
- The foundation (VPC, S3 endpoint, `github-actions-ecs-deploy` role) from [mosaic-stories/infrastructure](https://github.com/mosaic-stories/infrastructure) deployed first

## Application releases

Releases are automatic. `.github/workflows/build-push.yml` builds and pushes images to ECR, then the `deploy-ecs` job runs `.github/scripts/ecs-deploy.sh`:

1. Registers task definitions with the new image.
2. Runs the `migrate` one-off task (Alembic); a failure stops the release before any service changes.
3. Updates core-api, then web, and waits for stability.
4. Verifies the PRIMARY deployment and writes the SSM image tag.

| Push to | Deploys | Gate |
|---------|---------|------|
| `develop` | staging (also scales it to 1 with a 2 h auto-stop) | `DEPLOY_TARGET_STAGING=ecs` |
| `main` | production | `DEPLOY_TARGET_PROD=ecs` |

If either repo variable is not `ecs`, the legacy GitOps tag-bump path runs instead. Check with `gh variable list`. Rollback behaviour and redeploying an earlier tag are in [LEAN-RUNTIME.md](LEAN-RUNTIME.md#release-flow).

## Infrastructure changes (CDK)

All stacks are in `infra/cdk`. Context in `infra/cdk/cdk.json` selects the runtime: `leanRuntime: true`, `manageDns: "prod,staging"`, `dbCopy: false`, `legacyData: false`, `eksRoles: false`. There is no Neptune stack or `graph` flag any more.

```bash
cd infra/cdk
npm ci
npx cdk synth -q
npx cdk diff --all        # read-only; review before merging
```

`.github/workflows/cdk-deploy.yml` runs `cdk deploy --all` on pushes to `main`/`develop` that touch `infra/cdk/**`, so infrastructure changes are deployed by merging. Editing only `infra/config/runtime-env/*.yaml` does not match the path filter: run the workflow manually (`workflow_dispatch`). Context flags are not sticky; any manual deploy must pass the full set that `cdk.json` already carries. Stack order, flags and preconditions are in [LEAN-RUNTIME.md](LEAN-RUNTIME.md#stacks-context-flags-deploy-order).

## Verifying a deployment

```bash
aws ecs describe-services --cluster mosaic \
  --services mosaic-prod-core-api mosaic-prod-web \
  --query 'services[].{name:serviceName,running:runningCount,desired:desiredCount,rollout:deployments[?status==`PRIMARY`]|[0].rolloutState}'
curl -fsS https://api.mosaiclife.me/healthz
curl -fsSI https://mosaiclife.me | head -5
aws logs tail /mosaic/prod/core-api --since 15m
```

Then check the `mosaic-prod` CloudWatch dashboard and that no `mosaic-prod-*` alarm is in ALARM.

## Monitoring and operations

CloudWatch Logs (30-day prod, 7-day staging), dashboard `mosaic-prod`, nine prod alarms to SNS topic `mosaic-prod-alerts`, and saved Logs Insights queries. There is no Prometheus, Grafana or Jaeger in production. Shell access is via ECS Exec; ad-hoc scripts via `aws ecs run-task`. See [LEAN-RUNTIME.md](LEAN-RUNTIME.md#operating).

## Cost

Previously about $780/month; target about $75-90/month. The measured figure is to be recorded after the 7-day window (OpenSpec task 14.3) in the ADR.

## Legacy (EKS) - see EKS-RETURN.md

The previous EKS deployment (eksctl cluster, AWS Load Balancer Controller, External Secrets, Helm releases via ArgoCD and the `mosaic-stories/gitops` repo, Aurora, Neptune, LiteLLM, Cognito) was retired on 2026-11-28. The Helm charts under `infra/helm/` and the gitops repo are kept dormant. The manual EKS bootstrap steps that used to be here are gone; use [EKS-RETURN.md](EKS-RETURN.md) for the supported way back.
