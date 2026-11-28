# Database Setup

PostgreSQL setup for local development, staging and production.

## Overview

| Environment | Database | Where |
|-------------|----------|-------|
| Local | `core` on compose `postgres` | `localhost:15432`, user/password `postgres` |
| Staging | `core_staging` (owner `mosaic_staging`) | RDS instance `mosaic-lean-db` |
| Production | `core` (owner `mosaic_prod`) | RDS instance `mosaic-lean-db` |

Staging and production share one small RDS PostgreSQL 16 instance (`db.t4g.micro`, pgvector, private subnets, storage autoscaling to 50 GB, deletion protection, 7-day automated backups). It is defined in `MosaicRdsStack` (`infra/cdk`). Only tasks carrying the `mosaic-db-clients` security group can reach it. Aurora was deleted when the platform left EKS (see [ADR 0002](adr/0002-lean-ecs-runtime-with-eks-return-path.md)).

Credentials live in Secrets Manager (`mosaic/{prod,staging}/rds/credentials`); ECS injects the `url` key as the database URL at task start. After changing the secret, force a new deployment (`aws ecs update-service --cluster mosaic --service mosaic-prod-core-api --force-new-deployment`).

One-time bootstrap (roles, databases, `vector` extension) uses `infra/scripts/rds-bootstrap.sql`; the procedure is in [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md#database).

## Local development

```bash
docker compose -f infra/compose/docker-compose.yml up -d postgres
docker compose -f infra/compose/docker-compose.yml exec postgres psql -U postgres -d core

cd services/core-api
uv run alembic upgrade head
```

See [developer/LOCAL.md](developer/LOCAL.md) for the full local setup.

## Migrations

Alembic migrations run as part of every release. `.github/scripts/ecs-deploy.sh` runs the `mosaic-{env}-migrate` task (`alembic upgrade head`) before touching any service; if it fails the release stops and the running services are unchanged. Migrations are not rolled back with a service rollback, so keep them backward compatible with the previous image.

To check the current revision in production, use ECS Exec (needs the `session-manager-plugin`):

```bash
TASK=$(aws ecs list-tasks --cluster mosaic --service-name mosaic-prod-core-api --query 'taskArns[0]' --output text)
aws ecs execute-command --cluster mosaic --task "$TASK" --container core-api --interactive \
  --command "alembic current"
```

Migration logs are in `/mosaic/{prod,staging}/migrate`.

## Backup and recovery

- Automated backups with a 7-day point-in-time window.
- Point-in-time restore creates a new instance. The steps (restore, verify from a `mosaic-db-clients` task, then either repoint the secret or `pg_dump`/`pg_restore` back) are in [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md#database).
- Manual snapshot: `aws rds create-db-snapshot --db-instance-identifier mosaic-lean-db --db-snapshot-identifier mosaic-lean-db-$(date +%Y%m%d)`.

## Monitoring

CloudWatch alarms in prod (SNS `mosaic-prod-alerts`): `rds-cpu`, `rds-freeable-memory` and `rds-free-storage` (under 2 GB), plus the `mosaic-prod` dashboard. If CPU or memory stay high, look for runaway queries (`pg_stat_activity`) and, if sustained, resize to `db.t4g.small`. First moves per alarm are in [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md#operating).

## Troubleshooting

- **Tasks cannot connect:** confirm the task has the `mosaic-db-clients` security group, the secret's `url` is correct, and the task logs in `/mosaic/{env}/core-api` (`aws logs tail /mosaic/prod/core-api --since 15m`).
- **Release stopped at migrate:** read `/mosaic/{env}/migrate`; fix forward and push again. The old services keep running.
- **Too many connections:** check `pg_stat_activity` for idle sessions; the instance is small, so avoid raising pool sizes without resizing.
- **Disk filling:** find the growing table; storage autoscaling stops at 50 GB (`maxAllocatedStorage` in CDK).

## References

- [infra/DEPLOYMENT.md](../infra/DEPLOYMENT.md), [infra/LEAN-RUNTIME.md](../infra/LEAN-RUNTIME.md)
- [Archived EKS-era RDS guide](archive/eks-era/RDS_DEPLOYMENT_GUIDE.md)
