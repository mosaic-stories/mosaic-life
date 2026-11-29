## Why

The [Platform Direction Brief](../../../../docs/design/2026-10-platform-direction/brief.md) makes knowledge about a person the product, but production holds none: Neptune was deleted ([ADR 0002](../../../../docs/adr/0002-lean-ecs-runtime-with-eks-return-path.md)) and entity extraction is gated on a graph flag that is off. [ADR 0003](../../../../docs/adr/0003-postgres-knowledge-store.md) decides that PostgreSQL is the knowledge store and that the web app is the first app built on it. This change is the first slice: it creates the knowledge layer, fills it from stories, and gives members a place in the web app to see what was gathered and correct it.

## What Changes

- **Knowledge tables in PostgreSQL**: entities (people, places, events, objects) with stable identifiers, claims with provenance and review status, the stories that evidence each claim, and member review marks. Edges are a view over claims and existing relational tables.
- **Extraction writes claims.** After a story is indexed, the entities and relationships found in it are recorded as suggested claims carrying their source, model, confidence and evidence story. Nothing is written to a graph database.
- **Member review.** Eligible members mark a claim as right or not right. A claim's status follows the standing marks. Claims marked not right are excluded from AI context and are not revived by re-extraction.
- **Visibility follows evidence.** A claim is returned to a caller only when that caller can read a story that evidences it under the existing `story-access` rules.
- **Read and review API** for one legacy's knowledge, used by the web app.
- **Web app** (`apps/web`): a new section on the legacy page listing the gathered details with their source stories and provenance, and one-step review controls. The unused graph-context client hook is removed. No existing screen changes behavior.
- **AI context reads from PostgreSQL.** The traversal behind persona conversations is served by a PostgreSQL implementation, so `GRAPH_AUGMENTATION_ENABLED` can be turned back on.
- **Backfill** of existing stories into claims, idempotent and runnable as a one-off task.
- **Ownership**: the user data export gains a knowledge section; legacy, story and account deletion remove the knowledge that depended on them.
- **BREAKING (operational, no user-facing effect)**: the Neptune and Gremlin path is removed: both adapters, `NEPTUNE_*` and `LOCAL_GRAPH_*` settings, the `gremlinpython` dependency, the `neptune-local` and `graph-explorer` compose services, the CDK `graph` context flag with its Neptune stack and IAM statements, and the dormant Helm graph-explorer chart. The best-effort graph mirror writes for connections and member relationships are removed; their source rows are read directly.

## Capabilities

### New Capabilities

- `legacy-knowledge`: what the platform records as knowledge about a legacy (entities and claims), how it is gathered from stories, its provenance, visibility, review status, lifecycle with stories, legacies and accounts, and its place in the data export.
- `legacy-knowledge-review`: the member-facing surface in the web app where people see the details gathered about a legacy and mark each one as right or not right.

### Modified Capabilities

None. `story-access` already requires the same read decision on every surface; `legacy-knowledge` applies that rule to knowledge and references it instead of changing it.

## Non-goals

- The rest of the World API: bearer tokens and scopes, the full legacy snapshot with incremental sync, app state, events, webhooks, the generated SDK. Deferred per ADR 0003 decisions 8 and 9.
- The question engine, world definitions, the Memory House, asset generation.
- Members writing their own claims, editing entity names or attributes, or merging duplicate entities. The schema carries a merge redirect; the operation comes later.
- Automatic confirmation above a confidence threshold.
- Folding the Evolve Workspace context facts or conversation-derived `legacy_facts` into claims. They stay private drafting and memory aids.
- A durable job queue or change log. Extraction stays on the existing post-commit indexing path; the backfill repairs anything missed.
- Showing knowledge to people who are not members of the legacy.
- Embedding-based entity matching.
- Restoring Neptune data from its final snapshots.

## Open Questions

All resolved by owner decision on 2026-11-28, taking the recommended option in each case. No questions outstanding. The options considered are kept for the record.

1. **Which claims feed AI context?**
   - (a) Suggested and confirmed, excluding those marked not right. This matches what the graph did before, where extraction at confidence 0.7 or higher was used unreviewed.
   - (b) Confirmed only. Safer, but AI context stays empty until members review.
   → Decision: **(a)** Suggested and confirmed claims feed AI context; claims marked not right are excluded.
2. **Who can review?**
   - (a) `advocate` and above.
   - (b) Every member, including `admirer`.
   - (c) `admin` and `creator` only.
   → Decision: **(a)** `advocate` and above can review.
3. **Who can see gathered details in this slice?**
   - (a) Members only. `advocate` and above see suggested and confirmed details; `admirer` sees confirmed details only; non-members see nothing. Unreviewed machine inferences about named, possibly living people stay out of public view.
   - (b) Every member sees everything their story access allows.
   - (c) Also public, for details evidenced by public stories.
   → Decision: **(a)** Members only; `admirer` sees confirmed details only; nothing is public.
4. **Where do the new endpoints live?**
   - (a) `/api/world/v1/legacies/{legacy_id}/...` with session-cookie auth, marked experimental. The web app becomes the first client of the contract and nothing is rebuilt when the World API change lands.
   - (b) `/api/legacies/{legacy_id}/knowledge/...` now, moved later.
   → Decision: **(a)** `/api/world/v1/legacies/{legacy_id}/...`, session-cookie auth, marked experimental.
5. **What is the new legacy-page section called?**
   - (a) "People & Places" (events and keepsakes appear inside it).
   - (b) "Life Details".
   - (c) "Details", matching the Evolve Workspace context panel.
   → Decision: **(a)** "People & Places".
6. **When is graph-augmented AI context turned on in production?**
   - (a) As the last task, after the production backfill has been reviewed by the owner.
   - (b) Staging only in this change; production in a later one.
   → Decision: **(a)** Production is enabled as the last task, after the owner has reviewed the backfilled details.
7. **Design decisions D1 to D6 in design.md** each list options and a recommendation.
   → Decision: **Option A for each** (claims-centric data model, narrow read-only interface, visibility from evidence at read time, status derived from standing marks, World API endpoints, extraction on the existing indexing task with two flags).

## Impact

**Backend** (`services/core-api`)
- New models and one Alembic revision: `kg_nodes`, `kg_claims`, `kg_claim_evidence`, `kg_claim_votes`, view `kg_edges`.
- New `app/services/knowledge.py` (writes, status, lifecycle) and a read interface with a PostgreSQL implementation replacing `app/adapters/graph_adapter.py`, `neptune_graph.py`, `local_graph.py`, `graph_factory.py`.
- `app/services/ingestion.py`: extraction step writes claims; `_sync_entities_to_graph` removed.
- `app/services/connection.py`, `connection_request.py`, `member_profile.py`: graph mirror writes removed.
- `app/services/settings.py`: export and account deletion; story deletion sweep.
- New routes and schemas for reading knowledge and review marks.
- `scripts/backfill_entities.py` reworked to write claims.
- `app/config/settings.py`: Neptune and local-graph settings removed; `KNOWLEDGE_EXTRACTION_ENABLED` added. `pyproject.toml`: `gremlinpython` removed.

**Frontend** (`apps/web`)
- New `src/features/knowledge/` (API client, hooks, components).
- `src/features/legacy/components/SectionNav.tsx` and `LegacyProfile.tsx`: new section.
- Removed: `src/features/evolve-workspace/hooks/useGraphContext.ts` and `api/graphContext.ts` (no consumers).

**Infrastructure and local stack**
- `infra/cdk`: `graph` context flag, `neptune-database-stack.ts`, Neptune IAM statements, `@aws-cdk/aws-neptune-alpha`.
- `infra/compose/docker-compose.yml`, `infra/compose/neptune-local/`, `justfile`.
- `infra/helm/graph-explorer/` and Neptune values in `infra/helm/mosaic-life/`.
- `infra/config/runtime-env/{prod,staging}.yaml`: knowledge flags.

**Docs**: `CLAUDE.md`, `AGENTS.md`, `README.md`, `docs/architecture/MVP-SIMPLIFIED-ARCHITECTURE.md`, `docs/architecture/GRAPH-AUGMENTED-RAG.md`, `apps/docs` graph pages, `infra/LEAN-RUNTIME.md`, `infra/EKS-RETURN.md`, `openspec/config.yaml`.

**Cost**: no new infrastructure. The backfill is one lower-tier model call per existing story.
