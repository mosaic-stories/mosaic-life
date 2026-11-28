# Mosaic Life Infrastructure

Application infrastructure and deployment for Mosaic Life. Production and staging run on **ECS Fargate** with one small RDS PostgreSQL instance (moved from EKS on 2026-11-28; see [ADR 0002](../docs/adr/0002-lean-ecs-runtime-with-eks-return-path.md)).

## Where to look

| Need | Doc |
|------|-----|
| How code and infra reach production | [DEPLOYMENT.md](./DEPLOYMENT.md) |
| Operating it (alarms, ECS Exec, restores, staging up/down) | [LEAN-RUNTIME.md](./LEAN-RUNTIME.md) |
| Going back to Kubernetes | [EKS-RETURN.md](./EKS-RETURN.md) |
| First-time setup and daily commands | [QUICK_START.md](./QUICK_START.md) |
| CDK app details | [cdk/README.md](./cdk/README.md) |

## Division of responsibilities

- **[mosaic-stories/infrastructure](https://github.com/mosaic-stories/infrastructure)**: foundation (VPC, S3 endpoint, GitHub OIDC deploy roles).
- **This repository**: RDS, ECS cluster/ALB/services, Route53 records, alarms and dashboards, Bedrock guardrail (all CDK), runtime configuration, images and the release pipeline.

## Structure

```
infra/
├── cdk/             # AWS CDK app (RDS, ECS runtime, DNS, observability)
├── config/
│   └── runtime-env/ # Non-secret task environment per env (prod.yaml, staging.yaml)
├── scripts/         # RDS bootstrap SQL and helper scripts
├── compose/         # Docker Compose for local development
├── helm/            # DORMANT: Kubernetes charts kept for an EKS return
└── argocd/          # DORMANT: ArgoCD manifests kept for an EKS return
```

Release scripts live in `.github/scripts/` (`ecs-deploy.sh`, `ecs-scale.sh`, `staging-autostop.sh`).

## Common commands

```bash
just ecs-status [env]        # running/desired count, task definition, rollout state
just ecs-logs [env] [svc]    # tail CloudWatch logs (core-api | web | migrate)
just ecs-exec [env]          # shell in the running core-api task (ECS Exec)
just staging-up              # scale staging up (auto-stops after 2 h)
just staging-down            # scale staging to zero

cd infra/cdk && npm ci && npx cdk synth -q && npx cdk diff --all   # read-only
```

Infrastructure changes under `infra/cdk/**` are deployed by `cdk-deploy.yml` when merged to `main`/`develop`; do not run `cdk deploy` by hand unless following LEAN-RUNTIME.md (context flags are not sticky).

## Security

- Secrets live in AWS Secrets Manager and are injected into tasks at start; nothing sensitive is committed.
- Task roles are least-privilege per service (CDK); CI uses GitHub OIDC, no static credentials.
- Tasks run with read-only root filesystems; the database accepts connections only from tasks with the `mosaic-db-clients` security group.

## Related

- [AWS platform guide](../docs/AWS.md), [CI/CD](../docs/CICD.md), [Database setup](../docs/DATABASE_SETUP.md)
- Archived EKS-era docs: [docs/archive/eks-era](../docs/archive/eks-era/README.md)
