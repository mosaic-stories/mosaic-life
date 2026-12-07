# ADR 0004: Capture before the Memory House; jobs in PostgreSQL

Status: Proposed
Date: 2026-12-06
Deciders: Core Team
Consulted: [Capture, Tellers and Circles](../design/2026-12-capture-and-circles/design.md), [Phase 1 plan](../design/2026-12-capture-and-circles/phase-1-plan.md), `openspec/changes/page-to-story/` (proposal, design D2 and D11), [ADR 0003](0003-postgres-knowledge-store.md), [ADR 0002](0002-lean-ecs-runtime-with-eks-return-path.md)
Amends: [ADR 0003](0003-postgres-knowledge-store.md) ("Follow-on Changes", items 4 and 5; decision 9 gets its first concrete shape)

## Context

ADR 0003 listed the follow-on changes in this order: knowledge layer, World API foundation, question engine, Memory House, a second world definition. The first three have shipped.

The engine still takes in one thing: text typed by a signed-in member. The Memory House's first version shows photos in frames and audio on a phonograph, and the world snapshot carries neither. Legacies also need to be fuller before the House has rooms worth walking through. The [capture and circles direction](../design/2026-12-capture-and-circles/design.md) therefore puts three phases ahead of it: capture, then connect and curate, then spend and keys.

The first AI step of capture, `page-to-story`, is the first piece of work that cannot finish inside a request. Reading ten page images with a model takes tens of seconds and can fail partway. It needs durable background work. ADR 0003 decision 9 already says events and background work stay in PostgreSQL "when they are built", with a jobs table and no SNS or SQS. This ADR makes that concrete, because the worker's placement decides what runs in production.

Facts that bear on it:

- Production is one core-api task (0.5 vCPU / 1 GB) per environment on ECS Fargate, with one `db.t4g.micro` RDS instance (ADR 0002).
- Page reading spends nearly all its time waiting on Bedrock. The only real compute is Pillow resizing, about 100 ms a page.
- Staging scales to zero and stops after two hours, so any worker there is stopped and started with the service.
- The async engine uses SQLAlchemy's default pool of 5 plus 10 overflow. Nothing in core-api uses `SKIP LOCKED` today.

## Decision

**1. Order.** After the question engine the work runs in this order:

1. Capture: a recording, an uploaded audio file, a photographed letter or a photo becomes a story draft, with the original kept beside it.
2. Connect and curate: tellings of the same moment shown together, merge and correction of what was gathered, and named circles.
3. Spend and keys: AI use metered per member with an allowance, and member-supplied keys.
4. The Memory House, then a second world definition.

This replaces items 4 and 5 of ADR 0003's follow-on list, which now follow the three phases above. The web app remains the first app on the knowledge layer.

**2. Jobs are rows in PostgreSQL.** A `jobs` table holds durable work. A worker claims a row with `SELECT ... FOR UPDATE SKIP LOCKED` inside an `UPDATE ... SET status = 'running'`, and records a lease (`locked_by`, `locked_at`). No transaction is held open across a model call. Exclusivity during a run comes from the lease. A sweeper re-queues jobs whose lease has expired. Per-kind concurrency limits are kept exact across tasks by taking a transaction-scoped advisory lock for the short claim step. There is no SNS, SQS or other broker. The table's columns, retry rules and retention belong to `page-to-story` design D1.

**3. The worker runs inside core-api** (design D2, option a). It starts in the FastAPI lifespan as `JOBS_WORKER_CONCURRENCY` claim loops (default 2) plus one sweeper loop. On shutdown it stops claiming, waits up to `JOBS_SHUTDOWN_GRACE_SECONDS` for running handlers, then cancels them and releases their leases. If shutdown never runs, the lease covers it. `JOBS_WORKER_ENABLED=false` turns the worker off with no code change, and queued jobs wait.

**4. The separate service stays a one-line change** (design D2, option b). The worker is built as a module that can also run as `python -m app.jobs`, and tests use that entry point. Moving it to its own ECS service on the same image means setting that command on a new task definition in CDK and setting `JOBS_WORKER_ENABLED=false` on core-api. No application code changes.

## Alternatives Considered

1. **A separate ECS service for the worker now** (design D2, option b). It isolates CPU and memory from requests, at about $9 a month for one more Fargate task at 256/512, plus a CDK service, task definition and alarms to maintain. It is not chosen now because the work is mostly waiting, concurrency is capped at two with at most two decoded images of 10 MB each in memory, and traffic is about 1.4k requests a day. The cost and the extra release step buy isolation the workload does not yet need.
2. **SQS with a consumer.** Rejected by ADR 0003 decision 9. It adds a second store of work state to keep consistent with the database, a dead-letter path and an emulator for self-hosted and local runs, for volumes a table handles easily.
3. **A Postgres queue library or `LISTEN`/`NOTIFY` wake-ups.** Adds a dependency, or a connection held open per listener, for a latency gain nobody needs. A claim loop that sleeps two seconds when idle is simple and enough. `NOTIFY` can be added later without changing the table.
4. **Fire-and-forget background tasks in the request.** A restart or deploy loses the work, nothing records its state, and a reading that outlives its request has no retry or lease. Not durable.
5. **Keep the Memory House next.** The House would have no audio or captured pages to show, and legacies would still be thin. The cost of waiting is low because the House depends on this work.
6. **Leave the order in the direction document and ADR 0003 as they are.** The follow-on list in ADR 0003 would then contradict the work being built, so a reader of the ADRs would plan the wrong next step.

## Consequences

Positive:

- Durable background work with no new infrastructure, no new cost and one implementation in local development, staging, production and self-hosted installs.
- Jobs, captures and the rows they write share one database, so enqueueing a job in the same transaction as the request that needs it is possible.
- `recording-to-story`, `photo-intake` and `export-archive` register new job kinds instead of building their own machinery.
- The order is on record before the first table lands.

Negative / risks:

- The worker shares CPU, memory and the connection pool with requests on a small task. Mitigations are two loops at most, short database sessions, and a handler that holds no connection across a model call. At most three connections are in use by the worker at once, within the pool of 15. `core_api_job_duration_seconds` and the existing CPU alarm are the signals to move to option b.
- A core-api deploy or restart interrupts running jobs. The lease and sweeper recover them, and handlers must skip work already done, so a restart costs time but not data.
- Queued jobs wait while a task is stopped, including staging when it has scaled to zero. They run once it starts.
- Every instance of core-api runs the worker unless disabled. With more than one task, `SKIP LOCKED` and the advisory claim lock keep claims correct, but a task scaled out for request load also scales workers. That is acceptable at one task per environment and is a reason to move to option b before scaling out.
- A job table needs retention. The sweeper removes finished jobs on a schedule given in design D1.

## Revisiting the Worker's Placement

Move to a separate ECS service when any of these holds: request latency or the task's CPU alarm moves while jobs run, jobs begin to need real compute (audio transcoding in `recording-to-story` is the likely first), core-api needs to scale out for request load, or a deploy of core-api interrupts long jobs often enough to matter. No new ADR is needed for that move, because this decision names it. Replacing PostgreSQL as the queue does need one.
