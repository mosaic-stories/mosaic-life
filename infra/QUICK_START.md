# Infrastructure Quick Start

Fast path for working with the ECS Fargate runtime. Background: [DEPLOYMENT.md](./DEPLOYMENT.md) and [LEAN-RUNTIME.md](./LEAN-RUNTIME.md).

## Prerequisites

```bash
brew install just awscli gh node
brew install --cask session-manager-plugin   # for ECS Exec
aws sts get-caller-identity                  # confirm credentials for the Mosaic account
```

## Release (automatic)

Merging to `develop` deploys staging and merging to `main` deploys production. `build-push.yml` builds and signs the images, then `deploy-ecs` runs the `migrate` task and updates core-api and web. You do not deploy by hand.

```bash
gh run list --workflow build-push.yml --limit 5
just ecs-status prod
curl -fsS https://api.mosaiclife.me/healthz
```

## Staging

Staging scales to zero when idle.

```bash
just staging-up      # scale up; auto-stops after 2 h
just ecs-status staging
just staging-down
```

## Debugging

```bash
just ecs-logs prod core-api        # follow CloudWatch logs
just ecs-logs prod migrate         # migration task logs
just ecs-exec prod                 # /bin/sh in the running core-api task
```

## Infrastructure changes

```bash
cd infra/cdk
npm ci
npx cdk synth -q
npx cdk diff --all
```

Open a PR; `cdk-deploy.yml` deploys on merge. Editing only `infra/config/runtime-env/*.yaml` requires running the CDK Deploy workflow manually.

## Rollback

A failing rollout is rolled back automatically by the ECS circuit breaker. To redeploy an earlier image see [LEAN-RUNTIME.md](./LEAN-RUNTIME.md#release-flow).

## Troubleshooting

- **No running task for `ecs-exec`:** staging may be asleep (`just staging-up`).
- **Release stopped at migrate:** `just ecs-logs prod migrate` (or `staging`); services were not changed.
- **Alarms:** first moves per alarm are in [LEAN-RUNTIME.md](./LEAN-RUNTIME.md#operating).
- **Going back to EKS:** [EKS-RETURN.md](./EKS-RETURN.md).
