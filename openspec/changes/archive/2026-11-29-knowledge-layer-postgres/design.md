## Context

See proposal.md for motivation and [ADR 0003](../../../../docs/adr/0003-postgres-knowledge-store.md) for the architecture decision. The state this design starts from:

- `app/services/ingestion.py` runs entity extraction as step 6 of `index_story_chunks`, only when `GRAPH_AUGMENTATION_ENABLED` is true, and writes the result through `_sync_entities_to_graph` to a `GraphAdapter`. The flag is false in staging and production, so nothing is extracted.
- The extractor (`app/services/entity_extraction.py`) returns people (name, relationship context, confidence), places, events and objects. Entities under confidence 0.7 are dropped.
- Entity identifiers are slugs built from name and legacy (`normalize_person_id`, `place-<name>-<legacy>`), not stable keys.
- `GraphAdapter` has twelve methods. Application code calls two reads (`get_connections`, `get_related_stories`) from `app/services/graph_traversal.py`, and several writes from ingestion and from three best-effort mirrors (`connection.py`, `connection_request.py`, `member_profile.py`). `find_path` and `query` have no callers.
- Graph results are filtered after the fact against PostgreSQL by `app/services/graph_access_filter.py`. Story read policy lives in `app/services/story_access.py` (`visible_stories_criteria`, `can_read_story`).
- In `apps/web`, nothing renders graph data. `useGraphContext` and `api/graphContext.ts` have no consumers. The Evolve Workspace context panel uses the separate per-story, per-author `context_facts`.
- The legacy page (`features/legacy/components/LegacyProfile.tsx`) switches sections through `SectionNav` (`stories`, `media`, `links`, `ai`) driven by a `tab` query parameter.

Constraints: one `db.t4g.micro` shared by all data; PRs under 400 LOC; self-host parity; grief-sensitive copy.

## Goals / Non-Goals

**Goals:**

- One PostgreSQL schema that serves review in the web app now and the World API snapshot later without re-modeling.
- Review state that survives re-extraction and story edits.
- Knowledge visibility decided by the same policy code as story reads.
- Remove the graph database path without changing what the AI-context traversal returns for the same underlying data.
- Every group of work shippable on its own, with the backend landing before any visible change.

**Non-Goals:**

- Rewriting the traversal strategies as SQL-native queries, or removing the post-filter in `graph_access_filter.py`. Both keep working unchanged in this slice.
- Changing the extraction prompt or what it extracts.
- A general-purpose graph query surface.

## Decisions

Each decision lists the options considered, with the recommendation first. The owner selected Option A for every decision on 2026-11-28.

### D1: Data model

**Option A (recommended): claims as the single reviewable unit.** Four tables:

| Table | Holds | Key constraints |
|---|---|---|
| `kg_nodes` | An entity: `legacy_id`, `type` (person, place, event, object), `name`, `name_key` (normalized), `attrs` JSONB, `person_id` (set for the legacy's subject), `merged_into_id` | Unique `(legacy_id, type, name_key)` where `merged_into_id` is null; cascade on legacy delete |
| `kg_claims` | A fact: `subject_node_id`, `predicate`, `object_node_id` or `object_value`, `qualifier`, `source_kind` (extraction, member, app), `asserted_by_user_id`, `model_id`, `confidence`, `status`, `claim_key` | Unique `(legacy_id, claim_key)`; status check constraint |
| `kg_claim_evidence` | A story supporting a claim: `claim_id`, `story_id`, `role`, `confidence` | Unique `(claim_id, story_id)`; cascade on story and claim delete |
| `kg_claim_votes` | A member's review mark: `claim_id`, `user_id`, `vote` | Primary key `(claim_id, user_id)`; cascade on user and claim delete |

Every entity is introduced by an identity claim (predicate `is_a`). That makes "this person exists" reviewable, evidenced and visibility-checked by the same rules as "this person was his aunt", with one votes table and one review list. A story mentioning an entity is an evidence row on the identity claim; `role` (`about`, `mentions`, `set_at`, `references`) keeps the distinctions the graph drew with `WRITTEN_ABOUT`, `MENTIONS`, `TOOK_PLACE_AT` and `REFERENCES`.

Predicates in this slice: `is_a`, and the four relationship kinds `categorize_relationship` already produces (`family_of`, `worked_with`, `friends_with`, `knew`), with the extracted context text ("mother's brother") in `qualifier`. `claim_key` is a deterministic hash of subject, predicate and object, so the same fact found in several stories is one claim with several evidence rows.

`stories` gains `knowledge_extracted_at`, set whenever extraction completes for a story (including when it finds nothing), so the backfill can tell "not yet processed" from "nothing found".

A view `kg_edges` exposes typed edges for traversal: entity-to-entity claims, story-to-entity evidence, member-to-subject rows from `relationships`, story authorship from `stories`, and active `legacy_links`. The relational sources are read directly, which is why the mirror writes can go.

**Option B: generic node and edge tables** shaped like the old graph, with status columns on both. Familiar to the existing code, but review, evidence and visibility would need to be built twice (nodes and edges), and there is no natural home for multi-story evidence.

**Option C: extend `context_facts` or `legacy_facts`.** Both are per-user notes without subject, predicate or object, and are private by design. Stretching them would break their current use.

### D2: The graph seam

**Option A (recommended): a narrow read-only interface.** Replace `GraphAdapter` with a small `KnowledgeGraph` interface holding the two reads the traversal uses plus a health check, with one PostgreSQL implementation over `kg_edges`. It returns the same connection and story dictionaries `GraphTraversalService` consumes today, so that service, `GraphContextService` and `GraphAccessFilter` are untouched. Writes go through a knowledge service, not the seam. Claims with status `disputed` are excluded in the query.

This narrows what was first suggested (one PostgreSQL adapter behind the full existing interface): eight of the twelve methods are writes or have no callers, and emulating them would mean a generic node and edge store beside the claims tables.

**Option B: implement all twelve methods** over generic tables. Smallest diff to call sites, but keeps the mirrors and a second edge store alive.

**Option C: no seam; rewrite the six traversal strategies as SQL with visibility joined in.** The better end state, and it would retire the post-filter. It is larger and changes AI-context behavior that is hard to regression-test, so it is left for a later change.

### D3: Visibility

**Option A (recommended): decide at read time from evidence.** Knowledge reads join `kg_claim_evidence` to `stories` through the existing `visible_stories_criteria`, so a change to a story's visibility or status takes effect on the next read with nothing to sync. On top of that, a membership check gates the endpoints and members below `advocate` receive `confirmed` claims only (proposal question 3).

**Option B: copy visibility onto evidence rows**, as `story_chunks` does. Faster reads, but every visibility change must update the copies, and a missed update is a leak.

**Option C: members see everything.** Simplest, and it would expose content from `personal` stories to other members, which `story-access` forbids.

### D4: Review and status

**Option A (recommended): status derived from standing marks.** Any dispute mark makes the claim `disputed`; otherwise any confirm mark makes it `confirmed`; otherwise `proposed`. The status column is recalculated in the same transaction as each mark change. Extraction upserts never write status. A claim that loses its last evidence row is deleted if it has no marks; if it has marks it is kept and simply not returned, so a dispute survives the entity being edited out of a story and back in.

**Option B: disputes open a case that an admin resolves.** More control, and a workflow nobody has asked for.

**Option C: confirm by quorum or confidence threshold.** Deferred with auto-confirmation (proposal non-goals).

### D5: API shape

**Option A (recommended): the first World API endpoints**, session-cookie auth, tagged experimental in OpenAPI:

| Method and path (under `/api/world/v1/legacies/{legacy_id}`) | Returns |
|---|---|
| `GET /nodes?type=&status=&cursor=` | Entities with their claims, provenance, readable evidence (story id and title), the caller's own mark, and `can_review` |
| `GET /nodes/{node_id}` | One entity in the same shape |
| `POST /claims/{claim_id}/confirm`, `/dispute`, `/withdraw` | The claim after the mark is applied; all three are idempotent |

Authentication is the existing `require_auth`; the existing origin check covers the POSTs. Errors use the existing envelope; lists use cursor pagination. A claim the caller cannot see answers the same as one that does not exist.

**Option B: internal routes** under `/api/legacies/{legacy_id}/knowledge`, moved when the World API change lands. Avoids committing to paths early, at the cost of building the routes and the web client twice.

### D6: Write path and flags

**Option A (recommended): keep extraction on the existing indexing task.** Step 6 of `index_story_chunks` calls one knowledge-service operation that, in a single transaction, upserts entities and claims by key, replaces that story's evidence rows, removes orphans, and stamps `knowledge_extracted_at`. Two flags:

- `KNOWLEDGE_EXTRACTION_ENABLED` (new): gathering on save.
- `GRAPH_AUGMENTATION_ENABLED` (existing): AI context reads knowledge.

Separate flags let gathering and the backfill run before anything reads the result. An extraction lost to a restart is picked up by the backfill, which processes stories where `knowledge_extracted_at` is null.

**Option B: a durable jobs table now.** ADR 0003 points there, and it is the right home once asset generation and webhooks need it. For one idempotent task with a repair path it is not needed yet.

### Web app

The web app changes are additive. Existing screens:

| Screen | Effect of this change |
|---|---|
| Legacy page | New section, described below |
| Legacy page, AI Chat | No UI change. Answers can draw on related stories again once `GRAPH_AUGMENTATION_ENABLED` is on |
| Evolve Workspace, Context tool | None. It keeps its own per-story facts |
| Story reading and editing | None |
| Settings, data export | No UI change. The exported file gains a `knowledge` section |

New code lives in `src/features/knowledge/`: a typed API client and TanStack Query hooks (keys `['knowledge', legacyId, filters]`), and the section components. `SectionNav` gains one tab (id `details`, label "People & Places") shown only to members; `LegacyProfile` renders the section and accepts `?tab=details`. Review uses optimistic updates with rollback on failure and an undo affordance. The client reads `can_review` from the API and does not derive permissions from roles itself.

UI copy never uses the API's vocabulary:

| API term | In the UI |
|---|---|
| entity / node | detail (grouped as People, Places, Events, Keepsakes) |
| claim, status `proposed` | "Suggested from" followed by the story titles |
| status `confirmed` | "Confirmed by" followed by the member's name |
| confirm / dispute | "Looks right" / "Not right" |
| disputed group | "Marked as not right" |

The unused `useGraphContext.ts` and `api/graphContext.ts` are deleted. The client module is written against the World API paths so the generated SDK can replace it later without touching components.

### Observability

- Spans: `knowledge.story.replace` (attributes `story_id`, `legacy_id`, `claims_upserted`, `evidence_rows`, `claims_orphaned`), `knowledge.nodes.list`, `knowledge.claim.vote`, `knowledge.graph.connections`, `knowledge.graph.related_stories`, `knowledge.backfill.story`. The existing `entity_extraction.extract` span is unchanged; `entity_extraction.sync_graph` is removed.
- Metrics: `core_api_knowledge_claims_upserted_total{predicate,source}`, `core_api_knowledge_votes_total{vote}`, `core_api_knowledge_backfill_stories_total{outcome}`, `core_api_knowledge_read_duration_seconds{operation}`. The existing `ENTITY_EXTRACTION_ENTITIES` counter is kept; graph-adapter metrics tied to Neptune are removed.
- Log events: `knowledge.story.replaced`, `knowledge.claim.voted`, `knowledge.backfill.progress`, each with `legacy_id` and, where relevant, `story_id`, `claim_id`, `user_id`.

## Risks / Trade-offs

- [Extraction is noisy and members see wrong details] → Details are labelled as suggestions, shown to `advocate` and above only until confirmed, and removable with one action that also takes them out of AI context.
- [Duplicate entities for the same person under different names] → Accepted for this slice. Identifiers and the `merged_into_id` redirect exist from the first migration so a later merge does not break references.
- [Unreviewed inferences about living people become visible] → Members only; nothing is public. Visibility is evidence-based, so content from `personal` stories and drafts never reaches other members.
- [The PostgreSQL traversal returns different results from the old graph] → Contract tests port the fixtures in `tests/services/test_graph_traversal.py` and `test_graph_context.py` to a database-backed implementation. `GRAPH_AUGMENTATION_ENABLED` goes on in staging first.
- [Backfill cost or load on a micro instance] → One lower-tier model call per story, behind the existing AI concurrency guard, with `--limit`, resume by `knowledge_extracted_at`, and a dry run that reports the story count before any spend.
- [An extraction is lost when a task restarts mid-run] → The backfill's default pass repairs it. A durable queue is deferred (D6).
- [Two extraction passes per story remain: context facts and entities] → Unchanged from when the graph was on. Merging them is a later decision.
- [Removing CDK code changes deployed resources unexpectedly] → `graph` has been unset in CI since the migration, so removal is expected to synthesize to no resource changes. `cdk diff` against production context is the gate. The `graph.<domain>` name on the ACM certificate is left alone, because changing subject alternative names replaces the certificate.

## Migration Plan

1. Ship the schema (one Alembic revision; no data transformation). Downgrade drops the view, the four tables and the `stories` column.
2. Ship the write path with `KNOWLEDGE_EXTRACTION_ENABLED` false in staging and production; enable in staging, save a story, inspect rows.
3. Ship the read interface and remove the Neptune code and infrastructure definitions. Nothing in production reaches that code today because the graph flag is off.
4. Ship the API, export and deletion handling, then the web section.
5. Staging: run the backfill with `--dry-run`, then for real; enable `GRAPH_AUGMENTATION_ENABLED`; verify.
6. Production: enable gathering, run the backfill as a one-off ECS task (pattern in `infra/LEAN-RUNTIME.md`), owner reviews the result in the web app, then enable `GRAPH_AUGMENTATION_ENABLED` per proposal question 6.

**Rollback:** set both flags false to return to today's behavior (no gathering, no graph context); the web section then shows its empty state or existing data read-only. The schema can stay in place. Removing it is `alembic downgrade` by one revision, which discards gathered knowledge and review marks; the backfill can regenerate the knowledge but not the marks. The Neptune removal has no rollback path by design (ADR 0003).

## Open Questions

Deferrable; none changes the specs or task breakdown.

- Should `/api/stories/{story_id}/graph-context` get a web consumer (related stories on the story page) or be retired? It keeps working either way.
- Should the extractor return the sentence that supports each entity, so evidence can show an excerpt?
- When duplicates become a nuisance, is name similarity (`pg_trgm`, already installed) enough to suggest merges, or are embeddings needed?
