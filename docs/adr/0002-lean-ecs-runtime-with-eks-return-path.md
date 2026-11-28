# ADR 0002: Lean ECS Fargate Runtime with an EKS Return Path

Status: Accepted
Date: 2026-11-28
Deciders: Core Team
Consulted: `openspec/changes/archive/2026-11-28-lean-runtime-ecs-migration/` (proposal, design, tasks), [infra/LEAN-RUNTIME.md](../../infra/LEAN-RUNTIME.md), [infra/EKS-RETURN.md](../../infra/EKS-RETURN.md)
Supersedes (runtime parts of): [ADR 0001](0001-mvp-option-b.md) (LiteLLM, SNS/SQS and Helm/EKS deployment assumptions)

## Context

The platform ran on EKS with Aurora PostgreSQL, Neptune, a NAT gateway, Karpenter-managed nodes and a LiteLLM proxy. Measured baseline was about $780/month, of which about $360 was the EKS 1.33 extended-support surcharge alone. Traffic is roughly 1.4k requests/day, Neptune was idle (graph augmentation produced no user-visible value), and the team is small enough that cluster upgrades, add-ons and GitOps plumbing were a larger burden than the application itself.

The cost target is about $75-90/month without losing automated releases, backups, HTTPS/HSTS, alarms or the existing image and env contracts.

## Decision

Run production and staging on **ECS Fargate** with a single small RDS instance, and keep a documented path back to EKS.

- **Compute**: one ECS cluster `mosaic`. core-api (0.5 vCPU / 1 GB, FARGATE) and web (FARGATE_SPOT) per environment. Tasks run in public subnets with public IPs and read-only root filesystems.
- **No NAT gateway**: public-subnet tasks reach AWS APIs and the internet directly; security groups admit only the ALB.
- **Edge**: one shared CDK-owned ALB with host/path rules; Route53 alias records managed by CDK (`manageDns`).
- **Database**: RDS PostgreSQL 16 `db.t4g.micro` with pgvector, one instance holding `core` and `core_staging`; deletion protection and 7-day backups. Aurora and Neptune deleted (final snapshots kept 90 days).
- **AI**: core-api calls Amazon Bedrock directly (`AI_LLM_PROVIDER=bedrock`, `AI_EMBEDDING_PROVIDER=bedrock`) using `bedrock_models.yaml`. LiteLLM is no longer deployed. Graph augmentation is disabled.
- **Staging scales to zero**: deploys and the "Staging Up" workflow start it; it stops after 2 hours (EventBridge Scheduler) with a nightly 03:00 UTC backstop.
- **Release**: `build-push.yml` job `deploy-ecs` runs migrations as a one-off task, then updates services and verifies stability. Infrastructure deploys via `cdk-deploy.yml`.

## Alternatives Considered

Detail is in the `design.md` of `lean-runtime-ecs-migration`.

1. **Single EC2 instance with Docker Compose** - cheapest, but a single point of failure, manual patching and weaker deploy/rollback story; rejected for production.
2. **ECS on EC2 capacity** - lower per-vCPU cost at scale, but adds instance management, capacity providers and patching for a workload this small; Fargate's per-task pricing wins at this size.
3. **NAT instance instead of public-subnet tasks** - saves most of the NAT gateway cost but adds a host to patch and a failure domain; tasks in public subnets with locked-down security groups avoid it entirely.
4. **Stay on EKS, upgrade and shrink** - extended-support fees and add-on upkeep remain; Aurora and Neptune costs remain unless also replaced.

## Consequences

Positive:

- Roughly an order of magnitude lower monthly cost (see [Measured results](#measured-results)).
- Far fewer moving parts: no cluster upgrades, no ArgoCD, no external-secrets or external-dns operators.
- Simple, scripted releases and rollbacks with the ECS deployment circuit breaker.

Negative / risks:

- Single RDS instance in one AZ (no Multi-AZ): an instance failure means a restore from backup. Mitigated by 7-day PITR and alarms.
- Public IPs on tasks widen the attack surface relative to private subnets; mitigated by security groups that admit only the ALB.
- No graph features and no Prometheus/Grafana/Jaeger in production; observability is CloudWatch only.
- Staging is asleep by default (503 until started).
- Two deployment descriptions (ECS and dormant Helm) must be kept from rotting; see the maintenance list in [infra/EKS-RETURN.md](../../infra/EKS-RETURN.md).

## Return to EKS

The container images, the env contract (`infra/config/runtime-env/*.yaml`) and the RDS database are runtime-agnostic. Helm charts in `infra/helm/` and the `mosaic-stories/gitops` repo are kept dormant. Returning means recreating the cluster and add-ons, regenerating gitops values from the runtime-env files, adding a NAT gateway, supplying the new cluster's OIDC id (`-c eksOidcId=<id>`), allowing the node security group on RDS, and handing DNS over. Steps and rollback are in [infra/EKS-RETURN.md](../../infra/EKS-RETURN.md). Triggers to consider it: needing many services or sidecars, Kubernetes-native tooling, or a team size that justifies the platform overhead.

## Measured results

To be recorded after the 7-day measurement window (OpenSpec task 14.3).

| Metric | Before | Target | Measured |
|--------|--------|--------|----------|
| Monthly AWS cost | ~$780 | ~$75-90 | To be recorded |
| EKS extended-support charge | ~$360 | $0 | To be recorded |
| Prod availability, first 7 days | n/a | no sustained alarms | To be recorded |
| p95 API latency | To be recorded | <= 3 s (alarm threshold) | To be recorded |
