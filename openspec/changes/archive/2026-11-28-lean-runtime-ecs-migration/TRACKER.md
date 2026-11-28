# Lean runtime migration tracker (EKS → ECS Fargate + RDS)

Working checklist for finishing `lean-runtime-ecs-migration`. Work top to bottom and check items off as you go. Each item names its `tasks.md` ID in brackets. Check the matching box in [tasks.md](tasks.md) too, or reconcile both files before `/opsx:archive`.

- Plan and rationale: [proposal.md](proposal.md), [design.md](design.md), [tasks.md](tasks.md).
- Operator runbook: `infra/LEAN-RUNTIME.md`. Return path: `infra/EKS-RETURN.md`. Both are in PR #152 until it merges.

Status last verified: **2026-11-27** (the table below). Progress since then is recorded inline on each item; the last update was **2026-11-28**.

**Current state (2026-11-28, end of day):** prod and staging run on ECS Fargate + RDS `mosaic-lean-db`. EKS, Aurora, Neptune, LiteLLM and the NAT gateways are deleted. CI deploys both environments through ECS. Remaining: owner snapshot clean-up (5.3), reminders (5.4), the docs PRs (5.5/5.6), the cost check on or after 2026-12-05 (6.3), and the optional Phase 3 hardening (3.5–3.7), with `aws`, `kubectl` and `gh` against account 033691785857 / us-east-1.

---

## Where things stand

**The code is written. Most of it is not merged, and none of the new infrastructure is deployed.** Production still runs entirely on EKS + Aurora + Neptune, and the bill hasn't changed.

| Area | State on 2026-11-27 |
| --- | --- |
| Monthly cost | Aug $803 · Sep $775 · Oct $799 · Nov 1–26 $670 (≈ $25.8/day, ≈ $780/mo). EKS extended support alone is $12/day. Target ≈ $75–90/mo. |
| Production | EKS 1.33: 2× t3.medium nodes, plus core-api, web and prerender in `mosaic-prod` and LiteLLM in `aiservices`. Image `prod-80d2e05`. Site returns 200, `api/healthz` returns 200. Still uses `AI_LLM_PROVIDER=litellm`, and Aurora `db.t4g.medium`. |
| Graph flag [1.1] | Done. `GRAPH_AUGMENTATION_ENABLED=false` is live in the prod pod. |
| Neptune [1.2, 1.3] | **Still running and billing (~$70/mo).** PR #143 merged on 10-21 and CI ran the stack delete. The cluster and instance were *retained* (`DELETE_SKIPPED`), so the stack is stuck in `DELETE_FAILED` on its parameter groups and security group. Deletion protection is still on. The snapshot `mosaic-neptune-final-2026-10` exists. The Neptune secrets are already deleted. |
| EKS control-plane logging [1.4] | Still on, for all 5 log types (≈ $30/mo of CloudWatch vended logs). |
| Mimir data [1.5] | Done. `s3://mosaic-life-observability/metricsmimir/` is empty (the lifecycle expired it). The `mosaic-monthly` budget exists. |
| Bedrock alias catalog [2] | Merged to `develop` (#144). **Not on `main`.** |
| Startup/nginx portability [3] | PR #145 is open, targets `develop`, CI is green. |
| Foundation [4] | Infra PR #5 is open and mergeable. Not deployed: there's no S3 endpoint and no `github-actions-ecs-deploy` role. 2 NAT gateways are live. |
| CDK stacks [5–8, 10.2] | Stacked PRs #147 → #148 → #149 → #150 → #151 → #152, all open. **#147's base is the already-merged `feat/lean-runtime-1-neptune-decouple`**, so it has to be retargeted to `develop`. CI hasn't run on any of these. |
| Release workflow [9, 10.1] | PR #146 is open, targets `develop`, CI is green. Gap found: see step 1.4 below. |
| `develop` vs `main` | `develop` is 20 commits ahead. Nothing has been promoted since 2026-08-16. |
| ECS / RDS micro / SSM lean params | Nothing exists: no ECS clusters, no `/mosaiclife/{prod,staging}/image-tag`, no `/mosaiclife/lean/alarm-email`. |
| Staging | Not running anywhere. `mosaic-staging` is empty, there are no `stage.*` DNS records, and there's no `mosaic/staging/google-oauth` secret. |
| docs.mosaiclife.me | Already returns 503 (the docs deployment is scaled to 0). It isn't in the ECS plan. |

---

## Decisions to make before or along the way

- [x] **D-1 (2026-11-27: (a), drop Neptune now).** Neptune vs the Platform Direction Brief. The new `docs/Mosaic Life Platform Direction Brief.md` builds the World API and the question engine on the graph layer. This migration retires Neptune.
  - **(a) Recommended:** delete Neptune now from a fresh snapshot (saves ~$70/mo). When the graph comes back, run the existing local Gremlin adapter as a small Fargate task with EFS (≈ $5–10/mo), or restore the snapshot to Neptune.
  - (b) Keep Neptune until the direction work starts. This costs ~$70/mo, and it complicates the rest of the cutover: SG dependencies, `graph=neptune` flags, the secrets.
- [x] **D-2 (2026-11-27: (a), don't deploy docs until there's a developer ecosystem to serve).** docs.mosaiclife.me. It is already down.
  - **(a) Recommended:** delete the record at cutover and host the docs on S3 + CloudFront or GitHub Pages later if they're wanted.
  - (b) Add a third ECS service (~$3/mo on Spot).
- [x] **D-3 (2026-11-27: (a), one at a time with merge commits).** How to merge the stacked PR chain.
  - **(a) Recommended:** retarget and merge one at a time with merge commits (#143 and #144 used merge commits). Each merge triggers `cdk deploy --all` from `develop`, so you get a safe, incremental proof that `leanRuntime=false` changes nothing live.
  - (b) Collapse the stack into one PR. Fewer CI runs, but ~1,700 LOC in a single review.
- [x] **D-4 (2026-11-27: (a), per-env variables).** Fix for the staging deploy target (see step 1.4).
  - **(a) Recommended:** per-env variables `DEPLOY_TARGET_STAGING` and `DEPLOY_TARGET_PROD`.
  - (b) Temporarily set `DEPLOY_TARGET=ecs` for the weekend and freeze pushes to `main`.
- [x] **D-5 (2026-11-27: start immediately).** Cutover date. Phases 0–2 come first.

### Runtime options (already decided on 2026-10-03; listed for reference)

| Option | Est. monthly | Trade-off |
| --- | --- | --- |
| **A. ECS Fargate (public subnets, no NAT) + RDS t4g.micro. This is the current plan, and the code is written.** | ~$75–90 | No hosts to patch. CI deploys are already written. The circuit breaker handles rollback. Staging scales to zero. |
| B. Single EC2 (t4g.small) + docker compose, with RDS micro or Postgres on the box | ~$35–65 | Cheapest. But you patch the host, deploys and secrets are home-grown, and ~2,000 LOC of finished CDK and workflow code goes unused. |
| C. ECS on an EC2 capacity provider (Spot t4g) | ~$65–80 | Only ~$10 cheaper than A. Adds AMI patching and ENI limits. |

I recommend staying on A. The remaining work is merging and operating, not building. Each week of delay costs ≈ $160.

---

## Phase 0: Quick wins (no dependency on the cutover; ~1 h, ~$100/mo saved)

- [x] 0.1 [1.3] **Done 2026-11-28.** Snapshot `mosaic-neptune-final-2026-11` taken; instance, cluster and `MosaicNeptuneDatabaseStack` deleted. The older `-2026-10` snapshot is kept for now (owner's call). Take a fresh Neptune snapshot, then delete the orphaned cluster and finish the stack delete (per D-1a):
  ```bash
  aws neptune create-db-cluster-snapshot --db-cluster-identifier mosaic-neptune \
    --db-cluster-snapshot-identifier mosaic-neptune-final-2026-11
  aws neptune describe-db-cluster-snapshots --db-cluster-snapshot-identifier mosaic-neptune-final-2026-11 \
    --query 'DBClusterSnapshots[0].Status'          # wait for "available"
  aws neptune modify-db-cluster --db-cluster-identifier mosaic-neptune --no-deletion-protection --apply-immediately
  aws neptune delete-db-instance --db-instance-identifier mosaic-neptuneinstance1
  aws neptune wait db-instance-deleted --db-instance-identifier mosaic-neptuneinstance1
  aws neptune delete-db-cluster --db-cluster-identifier mosaic-neptune --skip-final-snapshot
  # once the cluster is gone, the param groups and SG can delete:
  aws cloudformation delete-stack --stack-name MosaicNeptuneDatabaseStack
  aws cloudformation wait stack-delete-complete --stack-name MosaicNeptuneDatabaseStack
  ```
  Once the new snapshot is `available`, delete `mosaic-neptune-final-2026-10` and track the new one in 5.4 below.
- [x] 0.2 [1.4] **Done by the owner 2026-11-28** (verified: logging disabled, 7-day retention). Turn off EKS control-plane logging and shorten retention:
  ```bash
  aws eks update-cluster-config --name mosaiclife-eks --logging \
    '{"clusterLogging":[{"types":["api","audit","authenticator","controllerManager","scheduler"],"enabled":false}]}'
  aws logs put-retention-policy --log-group-name /aws/eks/mosaiclife-eks/cluster --retention-in-days 7
  ```
- [x] 0.3 [1.5] Mimir prefix is empty and the budget exists. Nothing left to do.
- [x] 0.4 [1.6] **Done 2026-11-28.** The site returned 200 after the Neptune removal, and the stack no longer exists. Gate: the prod site works (log in, open a legacy, start an AI chat). `aws cloudformation describe-stacks --stack-name MosaicNeptuneDatabaseStack` returns "does not exist".

## Phase 1: Land the code (weeknights; no production behaviour change)

- [x] 1.0 **New, done 2026-11-28.** CI broke because `ubuntu-latest` moved to 26.04, which has no Python 3.12.3 build. #154 pins `'3.12'` and is merged to `develop`.

- [x] 1.1 [4.4] **Done 2026-11-28.** PR #5 merged (90e1da0). Foundation deployed: diff showed 4 adds and 1 policy change. The S3 gateway endpoint and `github-actions-ecs-deploy` exist; prod pods are unchanged and the site returns 200. **Infra repo.** Merge PR #5. Infra CI doesn't deploy, so deploy it by hand:
  ```bash
  cd ~/git/mosaic/infrastructure/infra/cdk && npm install && npx cdk diff   # expect: S3 endpoint + IAM adds, no replacements
  npx cdk deploy                                                            # or: just deploy-foundation
  ```
  Then confirm the EKS pods are Ready and the site is up. Confirm the S3 gateway endpoint and the `github-actions-ecs-deploy` role exist.
  - Separately, the infra repo has uncommitted work on `main`: the `justfile` observability and node recipes, `cluster.yaml` maxSize 2, and the observability finalizer. Commit it on a branch or discard it.
- [x] 1.2 [3] **Done 2026-11-28.** Merge #145 (nginx/startup portability) into `develop`. This is **required before any ECS web task works**, because the current `staging-87837b2` web image still hard-codes kube-dns and `core-api:8080`.
- [x] 1.3 [5.3] **Done 2026-11-28.** Both synth modes pass. The diff showed only the SES adds, statement reordering and one Sid rename. Before merging #147, run its gate locally on that branch:
  ```bash
  cd infra/cdk && npx cdk synth && npx cdk synth -c eksRoles=false -c leanRuntime=true
  npx cdk diff MosaicLifeStack MosaicStagingResourcesStack   # only reordering + SES adds on IRSA roles
  ```
- [x] 1.4 **Done 2026-11-28** (D-4a): #146 now uses `DEPLOY_TARGET_STAGING` / `DEPLOY_TARGET_PROD` (250c91e), and the #152 runbooks are updated (750af53). **New (gap).** In #146, `deploy-ecs` runs only when the repo-wide `vars.DEPLOY_TARGET == 'ecs'`, and that same switch turns off the EKS gitops bump for prod. So Saturday's "run the release workflow for develop" [11.3] won't deploy staging while prod is still on EKS. Fix per D-4 before merging #146:
  - (a) split it into `DEPLOY_TARGET_STAGING` and `DEPLOY_TARGET_PROD`, and pick the variable by `github.ref`; or
  - (b) set `DEPLOY_TARGET=ecs` from 11.3 to 12.5 and don't push to `main` in between.

  Fallback with no CI change: run `.github/scripts/ecs-deploy.sh staging staging-<sha>` locally.
- [x] 1.5 [9] **Done 2026-11-28.** Merge #146 (release workflow) into `develop`. Default target stays EKS.
- [x] 1.6 [5–8, 10.2] **Done 2026-11-28.** All six were merged with merge commits. Each was gated on `cdk diff` showing 0 changes to live stacks under the default context, on green CI and on a green `cdk-deploy`; prod returned 200 after each. Merge the CDK stack in order. For each PR: `gh pr edit <n> --base develop`, wait for CI, merge, then confirm the `cdk-deploy` run on `develop` is green and changed only what was expected.
  - [x] #147 shared IAM + runtime-env [5]
  - [x] #148 RDS stack + bootstrap + db-copy [6]
  - [x] #149 observability construct [8]
  - [x] #150 ECS runtime stacks [7.1–7.3]
  - [x] #151 DNS aliases, observability wiring, staging nightly stop [7.4, 10.1]
  - [x] #152 runbooks [10.2]
- [x] 1.7 **Done 2026-11-28.** Prod runs `prod-f8fd00c` on EKS after #157. The migration Job completed, `/`, `/healthz` and `/readyz` return 200, and `/api` proxies through the FQDN upstream. History: #155 merged on 2026-11-28 and built `prod-247cd93`, but ArgoCD hasn't rolled it out. Prod is still on `prod-80d2e05` and healthy. Two blockers surfaced:
  - [x] The `neptune-connection` ExternalSecret pointed at the deleted `mosaic/prod/neptune/connection` and failed every sync. Fixed in gitops PR #1 (merged): the `NEPTUNE_*` env is dropped and `externalSecrets.neptune.secretKey` is set to `""`.
  - [x] **The core-api image had no `greenlet`.** Fixed by #156 and promoted in #157. The Dockerfile ran `pip install .` against pyproject ranges, and `sqlalchemy>=2.0.32` now resolves to 2.1, which dropped greenlet. The PreSync migration hook failed, so prod was never touched. The fix is #156: build from `uv.lock` and declare `sqlalchemy[asyncio]`. Merge #156 to `develop`, then promote `develop` → `main` again, then confirm ArgoCD rolls out `prod-<sha>` and the migration Job succeeds.
  - Original step: promote `develop` → `main` with a PR. `main` needs the Bedrock resolver, the nginx changes and the ECS release jobs before prod can run on ECS. This is a normal EKS prod deploy, so check after the merge that the prod pods roll Ready. `start.sh` now exits on a migration failure instead of continuing.
- [x] 1.8 **Done by the owner 2026-11-28.** Confirm the prod Google OAuth client already lists the `https://stage-api.mosaiclife.me/...` callback (proposal.md assumes this). Check it in the Google Cloud Console.

## Phase 2: Pre-weekend prep (any evening; adds ~$15/mo for RDS)

- [x] 2.1 [11.0] **Done 2026-11-28.** `/mosaiclife/lean/alarm-email` is seeded, `/mosaiclife/staging/image-tag` = `staging-e447c78` and `/mosaiclife/prod/image-tag` = `prod-f8fd00c`, all built after #156. Seed SSM with tags built **after** 1.2 and 1.7, so the images contain the nginx changes:
  ```bash
  aws ssm put-parameter --name /mosaiclife/staging/image-tag --type String --value staging-<sha>
  aws ssm put-parameter --name /mosaiclife/prod/image-tag    --type String --value prod-<sha>
  aws ssm put-parameter --name /mosaiclife/lean/alarm-email  --type String --value <your address>
  ```
- [x] 2.2 [11.0a] Noted, and followed for every manual deploy. Note that flags are not sticky. Every manual lean deploy repeats `-c leanRuntime=true -c dbCopy=true -c manageDns=<envs>`.
- [x] 2.3 [11.1] **Done 2026-11-28.** `MosaicRdsStack` deployed (diff: adds only, including the Aurora ingress, which lives in this stack, so CI won't remove it). `mosaic-lean-db` runs PG 16.15. The bootstrap ran as a one-off db-copy task, creating the roles, `core` / `core_staging` and `vector`. **App-role passwords are in `mosaic/shared/rds-lean/app-roles`** (keys `mosaic_prod` and `mosaic_staging`); use them in 3.1 and 4.2. Deploy `MosaicRdsStack` with `-c leanRuntime=true -c dbCopy=true`. Run `infra/scripts/rds-bootstrap.sql` as `mosaic_admin` with generated passwords for `mosaic_prod` and `mosaic_staging`. Store the passwords; you'll need them in 3.1 and 4.2.

## Phase 3: Saturday, staging on ECS [11]

Follow `infra/LEAN-RUNTIME.md` → "Cutover runbook / Staging first". Record the result next to each item.

- [x] 3.1 [11.2] **Done 2026-11-28.** 37 tables, row counts match, took 58 s. vector 0.8.0 → 0.8.2. `mosaic/staging/rds/credentials` now points at `mosaic-lean-db` (`core_staging`, with a `url` key); the old Aurora values are kept as `AWSPREVIOUS`. `mosaic/staging/google-oauth` was created as a copy of prod. Run db-copy for staging **before** rewriting the staging secret. Then rewrite `mosaic/staging/rds/credentials` (add the `url` key) and create `mosaic/staging/google-oauth`.
- [x] 3.2 [11.3] **Done 2026-11-28.** The owner paused external-dns (verified: 0/0 replicas, no automated sync). `MosaicEcsRuntimeStack-shared` and `-staging` were deployed with `-c leanRuntime=true -c dbCopy=true -c manageDns=staging` (all adds). `DEPLOY_TARGET_STAGING=ecs` is set, and a dispatched release deployed `staging-e447c78`: migrate task OK, both services 1/1. The stacks were deployed without pausing external-dns. That's safe for staging, because external-dns only touches records it owns through TXT, and the CDK `stage*` records aren't its. **Owner to run before 4.4** (the auto-mode check blocked it):
  ```bash
  kubectl patch application external-dns -n argocd --type json -p '[{"op":"remove","path":"/spec/syncPolicy/automated"}]'
  kubectl scale deploy/external-dns -n kube-system --replicas=0
  ```
  Pause ArgoCD self-heal on external-dns and scale it to 0. There are no `stage.*` records to delete. Deploy `MosaicRdsStack`, `MosaicEcsRuntimeStack-shared` and `MosaicEcsRuntimeStack-staging` with `-c leanRuntime=true -c dbCopy=true -c manageDns=staging`. Deploy staging using the 1.4 path.
- [x] 3.3 [8.3] **Done 2026-11-28.** The owner confirmed the SNS subscription. `set-alarm-state` on `mosaic-prod-slow-responses` sent the ALARM and then the automatic OK through `mosaic-prod-alerts`. Run `aws cloudwatch set-alarm-state` on one alarm and confirm the email arrives. Also confirm the SNS subscription.
- [x] 3.4 [11.4] **The owner confirmed staging is functional (2026-11-28).** Smoke tests. Automated checks passed on 2026-11-28: `stage.` and `stage-api./healthz` return 200, `/readyz` returns `{"ready":true}` (RDS OK), HTTP→HTTPS redirects, `/api` routes to core-api, the CSP is present, and there are no errors in the core-api logs. Browser checks are for the owner. Staging auto-stops 2 h after each deploy; run the **Staging Up** workflow to restart it.
  - [ ] Google login
  - [ ] Legacy and story create/edit
  - [ ] Media upload and view
  - [ ] AI chat SSE, held for 10 min
  - [ ] Story-evolution SSE
  - [ ] Embedding write → similar-story search
  - [ ] Guardrail intervention
  - [ ] Email send
  - [x] HSTS present on `stage-api.*` (ALB listener header)
- [ ] 3.5 [11.4a] Non-root (`user: "1000"`) on core-api and web. Outcome: ____. This is required before prod.
- [ ] 3.6 [11.5] Prerender spike. Keep or drop: ____. Then update `runtime-env`. **Note 2026-11-28:** prod `runtime-env` already has `PRERENDER_HOST: ""`, so prod cuts over without prerender, and bots get the SPA.
- [ ] 3.7 [11.6] Rollback drill: confirm the circuit breaker restores the previous revision. Confirm `staging-down` gives a 503 and `staging-up` serves again.
- [x] 3.8 [11.7] **Done 2026-11-28.** 40 tables, row counts match, about 58 s. It also creates `pg_trgm` and `uuid-ossp`. `core_copytest` has been dropped.
- [x] 3.9 [9.3] **Done 2026-11-28.** Run 46173231925 (`workflow_dispatch` on `develop`) deployed staging through ECS.

## Phase 4: Sunday, prod cutover [12] (~30 min window; a brief 503 is OK)

- [x] 4.0 **New, pre-flight done 2026-11-28.** From `main` (f8fd00c), `cdk diff -c leanRuntime=true -c dbCopy=true -c manageDns=staging` shows only additions in `MosaicEcsRuntimeStack-prod` (services, 9 alarms, SNS topic, dashboard, rules); RDS, shared and staging are unchanged. Pre-cutover Aurora snapshot `mosaic-prod-aurora-precutover-2026-11-28` taken. **`mosaic-life-prod` has ArgoCD self-heal on, so pause it before 4.1 or the scale-to-0 gets reverted** (owner step; the auto-mode check blocks it).

- [x] 4.1 [12.1] **Done by the owner 2026-11-28, about 18:30 UTC** (verified: 0/0 replicas, no auto-sync, API returned 503). Pause self-heal, then stop EKS core-api:
  ```bash
  kubectl patch application mosaic-life-prod -n argocd --type json -p '[{"op":"remove","path":"/spec/syncPolicy/automated"}]'
  kubectl scale deploy/core-api -n mosaic-prod --replicas=0
  ```
  `kubectl scale deploy/core-api -n mosaic-prod --replicas=0`. Confirm Aurora `xact_commit` is flat.
- [x] 4.2 [12.2] **Done 2026-11-28, 18:32–18:33 UTC.** 40 tables, row counts match (users 15, legacies 13, stories 48, story_versions 119, media 19, ai_messages 302). `mosaic/prod/rds/credentials` now points at `mosaic-lean-db/core` as `mosaic_prod` with a `url` key; the Aurora values are kept as `AWSPREVIOUS`. Run db-copy for prod `core` and confirm the counts match. Update `mosaic/prod/rds/credentials` to point at RDS.
- [x] 4.3 [12.3] **Done 2026-11-28.** The stack deployed from `main` in 155 s. Both services run 1/1 on `prod-f8fd00c`. The migrate task exited 0 as a no-op. All four hosts returned 200 on both ALB nodes via `--resolve`. Deploy `MosaicEcsRuntimeStack-prod` with `-c leanRuntime=true -c dbCopy=true -c manageDns=staging`. Run the migrate task (expect a no-op). Check health through the ALB DNS name with a `Host` header.
- [x] 4.4 [12.4] **Done 2026-11-28, 18:38:46–18:39:57 UTC** (DNS gap about 70 s). 13 records deleted: 5 A records (apex, api, backend, frontend, docs) and 8 external-dns TXT records. The zone backup is in the session scratchpad as `zone-before.json`; the old target was `k8s-mosaiclifemain-f224d57bbc-998505279.us-east-1.elb.amazonaws.com`. CDK created 4 aliases to `mosaic-lean-alb`. Public DNS (8.8.8.8) and end-to-end checks return 200; docs no longer resolves (per D-2). Delete the external-dns A and TXT records for apex, `api`, `backend`, `frontend` and `docs` (per D-2). Redeploy with `manageDns=prod,staging`. Confirm with `dig` that they resolve to the new ALB.
- [x] 4.5 [12.5] **Done 2026-11-28.** #158 merged; its `develop` `cdk-deploy` updated only `CDKMetadata` in the lean stacks (CLI version), no real resources. `DEPLOY_TARGET_PROD=ecs` is set. Promotion #159 was the first ECS prod release (registered `mosaic-prod-*:2` with `prod-fc7434f`, migrate OK, services stable, SSM tag recorded); the site returned 200 throughout. Note: `build-push` and `cdk-deploy` both run on `main` pushes that touch `infra/cdk`. If CDK deploys after the ECS job, it re-registers the same image from SSM, which costs one extra rollout and is harmless. Original: PR #158 sets `leanRuntime: true`, `manageDns: "prod,staging"` and `dbCopy: true` (dbCopy stays on until 5.1); `cdk diff --all` shows 0 differences across 9 stacks. Remaining: merge #158, set `DEPLOY_TARGET_PROD=ecs`, promote `develop` → `main`, and confirm the ECS prod deploy. Commit `"leanRuntime": true` and `"manageDns": "prod,staging"` in `cdk.json`. Repeat the 3.4 smoke tests on prod. Set the prod deploy target to `ecs`. Push a trivial commit to `main` and confirm it deploys through ECS.
- [x] 4.6 [12.6] **Soak waived by the owner on 2026-11-28** after validating prod (14.2 done by the owner). **Rollback ready 2026-11-28.** Temporary rule `sgr-0f7e99100f0507d61` on the RDS SG `sg-0b21903ad8ead9ebf` allows the EKS cluster SG `sg-0d0163ef1d06ae931` on 5432; remove it in 5.2. **Soak ends about 2026-11-30 18:40 UTC.** The alarm topic subscription is `PendingConfirmation`; the owner needs to click the AWS email, then I'll run 3.3. Keep rollback ready for 48 h: add the EKS node SG to the RDS SG, and keep design.md "Rollback during the soak" open. Soak ends: ____.

## Phase 5: Decommission after the 48 h soak [13]

~~Not before 2026-11-30 18:40 UTC.~~ **The owner waived the soak on 2026-11-28 and Phase 5 started that day.** Until then, ArgoCD auto-sync on `mosaic-life-prod` and external-dns both stay **paused**. Re-enabling auto-sync would scale EKS core-api back up. EKS web and prerender still run on the old ALB and receive no traffic. Rollback steps: design.md "Rollback during the soak" and `infra/LEAN-RUNTIME.md`.

- [x] 5.1 [13.1] **Done 2026-11-28.**
  - [x] Snapshots: `mosaic-prod-aurora-final-2026-11` (available) and `mosaic-prod-aurora-precutover-2026-11-28`.
  - [x] #160: `legacyData: false` and `dbCopy: false`. The CI deploy removed the db-copy cluster, task definitions, roles and the Aurora ingress; the other stacks are unchanged. It also re-registered prod at `:3` with the same image (the SSM race noted in 4.5).
  - [x] Aurora instance deleted at 20:09 and cluster at 20:10 UTC; `MosaicAuroraDatabaseStack` and `MosaicLiteLLMSharedStack` deleted. The only database left is `mosaic-lean-db` (t4g.micro). Delete the Aurora cluster. It has `DeletionPolicy: Retain`, so delete the instance and cluster directly, then `MosaicAuroraDatabaseStack`, then `MosaicLiteLLMSharedStack` (one IAM role).

  Take the final Aurora snapshot `mosaic-prod-aurora-final-2026-MM`. Destroy `MosaicAuroraDatabaseStack` and `MosaicLiteLLMSharedStack`. In the same PR, set `"legacyData": false`.
- [x] 5.2 [13.2] **Done 2026-11-28.**
  - [x] Ingresses deleted. ArgoCD self-heal recreated `docs-prod`, so the `docs-prod` Application was deleted too (it has a resources finalizer).
  - [x] Old ALB deleted at 20:01 UTC; only `mosaic-lean-alb` remains.
  - [x] Delete the cluster. **Done 15:21 local (20:21 UTC):** "all cluster resources were deleted". Then the 2 Karpenter nodes were terminated, the temporary RDS rule `sgr-0f7e99100f0507d61` revoked, and the orphaned SGs `eks-cluster-sg-mosaiclife-eks-*` and `k8s-mosaiclifepreview-*` deleted; no EKS or k8s resources are left in the VPC. `just delete-cluster` fails locally because `render_config.py` needs PyYAML, so use `eksctl delete cluster --name mosaiclife-eks --region us-east-1 --disable-nodegroup-eviction --wait`. The node group and addon stacks are deleted. The first run stopped on an eksctl polling race ("stack does not exist") and is being re-run. **Karpenter launched 2 replacement nodes (c7i-flex.large, `general-purpose`) during the drain. Terminate them once the control plane is gone:** `i-08c9b748797ea9b63` and `i-05be5f116821e1769`.
  - [x] `eksRoles=false` (#161). The CI deploy removed `CoreApiRole` and `StagingCoreApiRole`; the site returned 200.
  - [x] Set `natGateways=0`: infra PR #6 merged (e567d90; `cdk.json` default `natGateways: 0`, override with `-c natGateways=2` for an EKS return) and the foundation was deployed. **0 NAT gateways**; the 2 NAT EIPs are released; RDS is available and its subnet group Complete; prod, staging and `/readyz` return 200. The diff was pre-verified: NAT ×2, EIP ×2 and 3 default routes destroyed; private subnets change only the `aws-cdk:subnet-type` tag, with **no replacement**.

  Delete the k8s ingresses and wait for the old ALB to disappear. Run `just delete-cluster` in the infra repo. Set `eksRoles=false` and redeploy. Redeploy the foundation with `-c natGateways=0`. Confirm there are 0 NAT gateways and no stray EIPs.
- [ ] 5.3 [13.3] **Partly done 2026-11-28.**
  - [x] 13 secrets scheduled for deletion on 2026-12-28 (30-day recovery; undo with `aws secretsmanager restore-secret --secret-id <name>`): 3× `eso-validation-*`, 3× LiteLLM, 2× pgadmin, 3× Grafana, `staging/debug-sse/token`, `shared/rds-lean/app-roles`.
  - [ ] **Owner** (the auto-mode check blocked backup deletion): delete the superseded Feb-2026 snapshots:
    ```bash
    aws rds delete-db-snapshot --db-snapshot-identifier mosaicdatabasestack-snapshot-databaseb269d8bb-9m8crswfwq2v
    aws rds delete-db-snapshot --db-snapshot-identifier mosaic-final-pre-aurora
    aws rds delete-db-cluster-snapshot --db-cluster-snapshot-identifier snapshot-pre-rds-delete-2026-02-26
    ```
    Keep `mosaic-pre-aurora-migration`, which the retired Aurora stack code references.
  - [ ] **Code cleanup (optional, about $0/month idle):**
    - `MosaicLifeStack`: Cognito pool plus `mosaic/prod/cognito-config`, `DomainEventsTopic` / `EventsQueue`, and the unused ACM cert `8168ff41…`;
    - `MosaicStagingResourcesStack`: the staging events topic and queue;
    - foundation (infra repo): the Karpenter SQS queue, 4 EventBridge rules and Karpenter/EKS GitHub roles.
  - **Correction:** do **not** delete the ACM validation CNAMEs for `chat.` and `graph.`. The in-use cert `2988e3f2…` (in `MosaicDnsCertificateStack`) has those SANs and needs the records to auto-renew (expires 2027-03-21).
  - `/aws/eks/mosaiclife-eks/cluster` holds about 126 GB and expires through its 7-day retention, so leave it.

  Remove the leftovers:
  - Karpenter SQS queue and EventBridge rules; events SNS/SQS (in code);
  - Cognito pool and `mosaic/prod/cognito-config`;
  - `mosaic/{prod,staging}/litellm/api-key`, `mosaic/shared/litellm/credentials`, `mosaic/{prod,staging}/pgadmin/credentials`, `mosaic/shared/grafana/*`, `mosaic/staging/debug-sse/token`;
  - the 3 `eso-validation-*` secrets;
  - the redundant ACM cert (two `mosaiclife.me` certs are issued);
  - the ACM validation CNAMEs for `chat.` and `graph.`;
  - the snapshot `snapshot-pre-rds-delete-2026-02-26`;
  - the db-copy ingress on the Aurora SG;
  - `mosaic/shared/rds-lean/app-roles`, once its passwords are in `mosaic/{prod,staging}/rds/credentials`;
  - `MosaicAlbAccessLogsStack`, if it only served the old ALB.
- [ ] 5.4 [13.5] Snapshots to delete about 90 days after they were taken:
  - `mosaic-neptune-final-2026-10` (2026-10-03) → **2027-01-01**
  - `mosaic-neptune-final-2026-11`, `mosaic-prod-aurora-final-2026-11` and `mosaic-prod-aurora-precutover-2026-11-28` (2026-11-28) → **2027-02-26**

  Add a calendar reminder for each date.
- [x] 5.5 [13.4] **Done 2026-11-28.** Merged:
  - #163, docs: CLAUDE.md, AGENTS.md, MVP-SIMPLIFIED-ARCHITECTURE.md with the cost table, a rewritten infra/DEPLOYMENT.md, and `docs/adr/0002-lean-ecs-runtime-with-eks-return-path.md`.
  - #162, code: `eksOidcId` CDK context replaces the hard-coded id; `requireEksOidcId()` fails clearly when it's missing, and EKS-RETURN.md is updated.
  - gitops #3: README dormant notice.

  Follow-ups: done in the docs sweep on 2026-11-28:
  - #165 archived 18 EKS-era guides to `docs/archive/eks-era/` and fixed the `DEPLOYMENT-GUIDE` link;
  - #166 replaced the `justfile` EKS recipes with `just ecs-*` and removed `preview-env.yml`;
  - #167 rewrote `infra/README.md`, `QUICK_START.md`, the CI/CD, AWS, DB and AI docs, and the MkDocs pages.

  Still left:
  - the stale remote branch `docs/dormant-notice` in gitops (from closed PR #2).

  Original scope: docs PR (CLAUDE.md, AGENTS.md, MVP-SIMPLIFIED-ARCHITECTURE.md with the cost table, infra/DEPLOYMENT.md, ADR 0002), a code PR (`eksOidcId` context instead of the hard-coded id, plus an EKS-RETURN.md note) and a gitops README dormant-notice PR. Move the hard-coded OIDC id `D491975E…` (5 stacks) into context, or drop it. Update the docs (`CLAUDE.md`, `MVP-SIMPLIFIED-ARCHITECTURE.md`, `infra/DEPLOYMENT.md`). Add the ADR "Lean ECS runtime with EKS return path". Add a dormant notice to the gitops README.
- [x] 5.6 [13.6] **Done 2026-11-28.** `tsc --noEmit`, `cdk synth` and `cdk diff --all` (0 differences) pass. Synth with `-c eksRoles=true` fails as intended without `eksOidcId` and passes with it. The backend half of `just validate-all` passed locally; the frontend checks passed in PR CI. Gate: `just validate-all` passes, and `cdk synth` passes in both runtime modes.

## Phase 6: Verify and close out [14]

- [ ] 6.1 [14.1] Compose stack with direct Bedrock: chat, story evolution and embedding work, and the `bedrock.model_resolved` logs appear.
- [x] 6.2 [14.2] **The owner validated the prod user flow on ECS on 2026-11-28.** Alarms are OK and the alarm email was delivered (3.3). Full prod user flow on ECS. Latency: ____ · alarms OK · a `request-by-id` query returns logs for one `trace_id`.
- [ ] 6.3 [14.3] Cost Explorer 7 days after cutover. Daily run rate: $____ (target ≈ $2.5–3/day). Record it in the ADR.
- [x] 6.4 **Done 2026-11-28.** `tasks.md` reconciled (58 done, 7 carried over: 11.4a, 11.5, 11.6, 13.3, 13.5, 14.1, 14.3), and the change archived. Reconcile [tasks.md](tasks.md) with this file, then run `/opsx:archive lean-runtime-ecs-migration`. Update the memory note on the cost migration.
