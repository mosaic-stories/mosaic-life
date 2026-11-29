# AWS Platform Checklist

Concise guide for provisioning and operating the AWS foundation that hosts Mosaic Life. Production and staging run on ECS Fargate (moved from EKS on 2026-11-28, see [ADR 0002](adr/0002-lean-ecs-runtime-with-eks-return-path.md)). Deployment is in [infra/DEPLOYMENT.md](../infra/DEPLOYMENT.md); operations are in [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md).

---

## Provisioning Approach
- **Infrastructure as Code:** AWS CDK in `infra/cdk` for the application runtime (RDS, ECS cluster/ALB/services, Route53 records, alarms, IAM, Bedrock guardrail). Foundation (VPC, S3 endpoint, GitHub OIDC deploy role) lives in [mosaic-stories/infrastructure](https://github.com/mosaic-stories/infrastructure).
- **Changes deploy by merge:** `cdk-deploy.yml` runs `cdk deploy --all` for pushes to `main`/`develop` touching `infra/cdk/**`. Review with `npx cdk diff --all` first.
- **Environment layout:** one AWS account, one VPC, one ECS cluster (`mosaic`) and one ALB shared by prod and staging, separated by services, databases (`core`, `core_staging`), secrets and log groups.

## Core Networking
- **VPC:** Tasks run in public subnets with public IPs; there is no NAT gateway. RDS sits in private subnets.
- **Security groups:** `mosaic-{env}-tasks` admits 8080 from the ALB only; core-api tasks also carry `mosaic-db-clients`, the only source RDS accepts.
- **Endpoints:** an S3 gateway endpoint from the foundation stack.

## Compute & Containers
- **ECS Fargate:** services `mosaic-{prod,staging}-core-api` (0.5 vCPU / 1 GB) and `mosaic-{prod,staging}-web` (Fargate Spot). Read-only root filesystems; shell access through ECS Exec.
- **Staging** scales to zero when idle (Staging Up/Down workflows, 2 h auto-stop, nightly 03:00 UTC stop).
- **Registry:** ECR. **No EKS cluster exists**; Helm charts and ArgoCD manifests are kept dormant ([infra/EKS-RETURN.md](../infra/EKS-RETURN.md)).

## Storage & Data
- **S3:** media buckets with versioning and encryption.
- **RDS PostgreSQL 16** `mosaic-lean-db` (`db.t4g.micro`, pgvector, 7-day backups, deletion protection). See [DATABASE_SETUP.md](DATABASE_SETUP.md).
- **Knowledge layer:** gathered people, places and events live in PostgreSQL (see [ADR 0003](adr/0003-postgres-knowledge-store.md)). Neptune was retired in 2026-10 and its infrastructure code has been removed.
- **Secrets:** Secrets Manager (`mosaic/{env}/...`) injected into tasks at start; non-secret config in `infra/config/runtime-env/{env}.yaml`; image tag per environment in SSM.

## Identity & Access Management
- **Workloads:** per-service ECS task and execution roles defined in CDK, least privilege (S3, SES, Bedrock, Secrets Manager).
- **CI:** GitHub OIDC roles (`github-actions-ecr-push`, `github-actions-ecs-deploy`, `github-actions-cdk-deploy`); short-lived credentials only.
- **Auth:** Google OAuth in production; Keycloak for local/offline development. Cognito is not used.

## Edge & Security
- **ALB:** `mosaic-lean-alb` with host/path rules, HTTPS listener, ACM certificate, HSTS via listener attribute.
- **Route53:** CDK-managed alias records (`manageDns`); `docs.mosaiclife.me` is not deployed.

## AI Services
- **Bedrock:** called directly by core-api with the alias catalog `services/core-api/app/config/bedrock_models.yaml`; guardrail configured in the runtime env. LiteLLM is not deployed in AWS. See [ai-models.md](ai-models.md).
- **Messaging:** no SNS/SQS event bus (SNS is used only for alarm notifications).

## Monitoring & Logging
- **CloudWatch Logs:** `/mosaic/{prod,staging}/{core-api,web,migrate}` (30-day prod, 7-day staging), saved Logs Insights queries, dashboards `mosaic-prod` / `mosaic-staging`.
- **Alarms:** nine prod alarms to SNS `mosaic-prod-alerts` (healthy targets, ALB/target 5xx, latency, RDS CPU/memory/storage, app errors).

## Backup & DR
- RDS automated backups and point-in-time restore (procedure in [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md#database)); everything else is rebuilt from CDK and ECR images.

## Governance & Cost
- Standard tags via CDK. Target run cost is roughly $75-90/month (it was about $780/month on EKS).

## Validation Checklist
- [ ] `npx cdk synth` and `cdk diff --all` clean in `infra/cdk`.
- [ ] Services at desired count, rollout `COMPLETED` (`just ecs-status`).
- [ ] No `mosaic-prod-*` alarm in ALARM; `/healthz` returns 200.
- [ ] RDS backups enabled and a restore rehearsed.
- [ ] Tags and cost reports reviewed monthly.

---

## Reference Runbooks
- [infra/DEPLOYMENT.md](../infra/DEPLOYMENT.md) and [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md)
- [infra/EKS-RETURN.md](../infra/EKS-RETURN.md)
- Archived: [Kubernetes/EKS checklist](archive/eks-era/KUBERNETES.md)
