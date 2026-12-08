# ADR 0003: PostgreSQL as the Knowledge Store; Neptune Path Removed

Status: Accepted
Date: 2026-11-28
Deciders: Core Team
Consulted: [Platform Direction Brief](../design/2026-10-platform-direction/brief.md), `openspec/changes/archive/2026-11-29-knowledge-layer-postgres/` (proposal, design, tasks), [ADR 0002](0002-lean-ecs-runtime-with-eks-return-path.md)
Supersedes (graph parts of): [ADR 0001](0001-mvp-option-b.md) (a separate Graph service on Neo4j as the path for relationships and traversal)
Amends: [ADR 0002](0002-lean-ecs-runtime-with-eks-return-path.md) ("Graph augmentation is disabled", "No graph features")

## Context

The Platform Direction Brief reframes Mosaic Life as a knowledge layer about a person, with many surfaces on top: the web app, a 2D game, voice, print, and apps other people build. That layer needs entities and relationships, vectors, stored artifacts, and security boundaries that hold for every surface. ADR 0002 deleted Neptune for cost a few weeks after the brief was written, so the brief's graph assumptions no longer match what runs.

What the repo and the AWS account show as of this date:

- Production is one RDS PostgreSQL 16 `db.t4g.micro` with pgvector in use (`story_chunks`, `conversation_chunks`). No Neptune cluster exists.
- The October cost review recorded Neptune at about 141 MB with zero requests in 30 days.
- Only two graph reads are called from application code (`get_connections`, `get_related_stories`). `find_path` and the raw-query escape hatch have no callers.
- Most of what Neptune held was a best-effort mirror of PostgreSQL rows: connections, member relationships, legacy links. Only extracted people, places, events and objects lived there alone.
- Entity extraction is gated on `GRAPH_AUGMENTATION_ENABLED`, which is off in production and staging. No entities are being extracted or stored anywhere today.
- The cheapest always-on Neptune instance (`db.t4g.medium`) is $0.093/hour in us-east-1, about $68/month before storage. Neptune Serverless has a floor of 1 NCU and does not scale to zero. The whole platform's target is $75-90/month.
- The brief requires self-host parity: every capability must work on a self-hosted instance with no hosted-only dependency.

## Decision

**PostgreSQL is the knowledge store. There is no graph database, and the Neptune path is removed for good.**

1. **Knowledge lives in PostgreSQL tables.** Entities are rows with stable UUID identifiers. Facts are claims: subject, predicate, object (another entity or a literal value), with provenance, confidence, evidence and a review status. An edge is a claim whose object is an entity; edges are read through a view, not synced to a second store. Traversal is SQL. Per-legacy graphs are hundreds to low thousands of nodes, which recursive queries on indexed tables handle easily.
2. **The Neptune and Gremlin path is deleted**, not kept dormant: both adapters, the `NEPTUNE_*` and `LOCAL_GRAPH_*` settings, the `gremlinpython` dependency, the `neptune-local` and `graph-explorer` compose services, the CDK `graph=neptune` flag and Neptune stack, and the dormant Helm graph-explorer chart. Every environment, including self-hosted, runs the one PostgreSQL implementation. The seam that remains is a narrow read-only interface with a single implementation.
3. **Neptune's old contents are not restored.** The knowledge layer is rebuilt by re-extracting from stories into claims. The final Neptune snapshots are not a restore path and lapse on the existing retention schedule (issue #173).
4. **Vectors stay in pgvector.** When memory pressure appears, the levers in order are `halfvec`, 512-dimension embeddings, then `db.t4g.small`. Amazon S3 Vectors may later sit behind an adapter as a hosted-only optimization; pgvector stays the default so self-hosting keeps working.
5. **Artifacts stay in the existing media bucket** through `StorageAdapter`. Generated assets, when they arrive, go under a `generated/` prefix. The first reference game ships with **static sprites only**. Image generation sits behind a provider adapter whose default is "none"; a bring-your-own-key provider can follow. Amazon Bedrock lists no active text-to-image model in us-east-1 as of this date.
6. **The web app is the first app on the knowledge layer and remains a primary interface.** New knowledge features in `apps/web` are built against the same API contract other apps will use, so the contract is exercised by real use before anyone else depends on it.
7. **PostgreSQL remains the only authorizer, now including knowledge.** A claim is visible to a caller only through evidence that caller may read under the existing story-access rules. An entity is visible only through a visible claim. App state, when it arrives, lives in its own schema keyed to entity identifiers and never writes into knowledge tables.
8. **Support for outside apps is deferred.** The owner will be the only app author for now. Bearer tokens with scopes, OAuth-style consent, an edge layer (CloudFront or WAF) and webhooks wait until an outside app is planned. Until then, first-party clients use the session cookie, which is accepted only from first-party origins.
9. **Events and background work stay in PostgreSQL when they are built**: an append-only change log written in the same transaction as each change (serving incremental sync, SSE and later webhooks) and a jobs table for durable work. No SNS or SQS. This is direction for later changes, not part of the first slice.

## Alternatives Considered

1. **Bring Neptune back.** At least $68/month for the smallest always-on instance, close to doubling the bill for a dataset that fits in one small table. It also fails self-host parity unless a second implementation is maintained beside it.
2. **Apache AGE (openCypher inside PostgreSQL).** No evidence that Amazon RDS supports the extension, so it would mean self-managing PostgreSQL and giving up RDS backups and patching for query syntax the workload does not need.
3. **Native SQL property graphs (SQL/PGQ).** Reverted from PostgreSQL 19 before release, and RDS currently offers up to PostgreSQL 18. The tables chosen here can take a property-graph definition later if it lands.
4. **An embedded graph engine in the API container.** Needs persistent disk on Fargate, a second store to back up and export, and a sync path. That is more moving parts than the data size justifies.
5. **Amazon S3 Vectors as the vector store.** Cheap and generally available, but it separates the visibility filter from the vector query and breaks self-host parity. Held as a later hosted-only adapter.

## Consequences

Positive:

- No added infrastructure cost for graph, vector or artifact storage.
- One implementation in local development, staging, production and self-hosted installs.
- Knowledge reads, visibility checks, cascade deletes and export run in one database and one transaction model.
- Graph-augmented AI context can be switched back on at no cost once the claims tables are populated.

Negative / risks:

- Deep or cross-legacy traversals will be slower in SQL than in a graph engine. Nothing needs them today.
- Knowledge, vectors and transactional data share one `db.t4g.micro`. The existing RDS memory and CPU alarms are the signal to resize.
- Extracted claims are unreviewed machine output until a member confirms them. They need a review surface and conservative visibility, which the first slice provides.
- Entities are matched by normalized name within a legacy, so duplicates such as "Grandma Rose" and "Rose" will appear until a merge operation is built. Identifiers carry a merge redirect from the start so that later merges do not break references.

## Reintroducing a Graph Database

This needs a new ADR. Triggers worth considering it: a product feature that requires traversals across many legacies at once, traversal queries that stay slow after indexing and a larger instance, or a self-hostable graph engine that RDS supports natively. The read interface kept by this decision is where an alternative implementation would attach.

## Corrections to the Brief

The brief stays the statement of intent. These points in it no longer hold:

- **Current state, Graph row**: Neptune is deleted and extraction is off, so there are no entities today.
- **Where claims live**: the lean was a PostgreSQL table mirrored to graph edges. There is no mirror; edges are a view over claims.
- **Asset generation**: the lean was a Bedrock image model through LiteLLM. LiteLLM is no longer deployed and Bedrock has no active text-to-image model in us-east-1. Static sprites first, provider adapter later.
- **Token auth, webhooks, consent**: deferred until an outside app is planned (decision 8).
- **Document locations**: the brief points at `docs/plans/`, which is read-only history. Decisions go in ADRs and work goes through OpenSpec changes.
- **Not covered by the brief**: claim visibility. Without the rule in decision 7, a fact extracted from a private story would leak through any legacy-wide read.

## Follow-on Changes

Each is its own OpenSpec change, in this order:

1. `knowledge-layer-postgres` (first slice): knowledge tables, extraction writing claims, backfill, member review in the web app, Neptune removal.
2. World API foundation: legacy snapshot with incremental sync, app state, change log and SSE, generated SDK. Tokens and scopes join when an outside app is planned.
3. Question engine, house lens first.
4. Memory House with static sprites, built only on the API.
5. A second world definition to find what the contract is missing.

2026-12-06 note: [ADR 0004](0004-capture-before-memory-house.md) reorders items 4 and 5. Capture, then connect and curate, then spend and keys now come before the Memory House and the second world definition. It also records where the jobs worker runs, which gives decision 9's jobs table its first concrete form.
