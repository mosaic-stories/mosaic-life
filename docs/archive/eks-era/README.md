# Archived: EKS-era documentation

These documents describe the Mosaic Life platform as it ran on EKS with ArgoCD GitOps, LiteLLM on Kubernetes, Aurora and Neptune. They were archived on 2026-11-28 when production moved to ECS Fargate. They are kept for history and for the EKS return path, and they no longer describe the running system. Current docs: [infra/DEPLOYMENT.md](../../../infra/DEPLOYMENT.md), [infra/LEAN-RUNTIME.md](../../../infra/LEAN-RUNTIME.md), [infra/EKS-RETURN.md](../../../infra/EKS-RETURN.md) and [ADR 0002](../../adr/0002-lean-ecs-runtime-with-eks-return-path.md).

## Archived files

- `KUBERNETES.md` - Kubernetes and EKS design checklist (topology, namespaces, ingress).
- `RDS_DEPLOYMENT_GUIDE.md` - Deploying RDS and wiring it into the EKS cluster via External Secrets.
- `INFRASTRUCTURE_SETUP.md` - Original EKS-based infrastructure setup summary (VPC, EKS, CDK stacks).
- `cicd/README.md` - CI/CD pipeline with GitHub Actions, ArgoCD and preview environments.
- `cicd/QUICK-START.md` - Setup walkthrough for the EKS/ArgoCD CI/CD pipeline.
- `cicd/SHA-BASED-DEPLOYMENTS.md` - SHA image tagging and GitOps deployment flow.
- `cicd/SHA-DEPLOYMENT-IMPLEMENTATION.md` - Implementation summary of SHA-based GitOps deployments.
- `cicd/SHA-DEPLOYMENT-TEST-PLAN.md` - Test checklist for SHA-based GitOps deployments.
- `cicd/INFRASTRUCTURE_CHANGE.md` - Note on moving CI/CD IAM and EKS RBAC into the infrastructure repo.
- `iam/setup-instructions.md` - Deprecated AWS and Kubernetes setup for GitHub Actions CI/CD.
- `ops/GITOPS-SETUP.md` - GitOps repository layout and setup.
- `ops/GITOPS-MIGRATION-TEST.md` - Testing checklist for the multi-source ArgoCD migration.
- `ops/litellm-setup-runbook.md` - One-time LiteLLM setup on EKS with Aurora.
- `ops/ALB-DNS-SETUP.md` - Shared ALB, AWS Load Balancer Controller and external-dns setup.
- `ops/SHARED-SERVICES.md` - Original shared-services requirements (EKS, ArgoCD, Cognito, SNS/SQS).
- `ops/SES-EMAIL-FIX.md`, `ops/SES-EMAIL-FIX-SUMMARY.md`, `ops/SES-EMAIL-TROUBLESHOOTING.md` - SES email fix for the Helm/IRSA deployment.
