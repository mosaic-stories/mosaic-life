# Mosaic Life Platform Direction Brief

> **Note (2026-11-28):** This brief is kept as the original statement of intent. Parts of it were overtaken by events: Neptune was deleted ([ADR 0002](../../adr/0002-lean-ecs-runtime-with-eks-return-path.md)) and PostgreSQL is now the knowledge store. See [Corrections to the Brief](../../adr/0003-postgres-knowledge-store.md#corrections-to-the-brief) in ADR 0003 before relying on its graph assumptions.
>
> **Note (2026-12-05):** The order after the question engine changed. Capture, tellers and circles now come before the Memory House. See [Capture, Tellers and Circles](../2026-12-capture-and-circles/design.md).

Oct 20, 2026 · @Joe Hewitt

## Purpose

This brief gives a coding agent the new direction for Mosaic Life so the first planning conversation starts from a shared picture. Paste it as opening context, then ask the agent for a gap analysis of the repo against the target architecture and a proposed PR sequence, not code. Every contract below is a draft to be corrected against the real code; where this brief and the repo disagree, the repo is the fact and the brief is the intent.

## The reframe

Mosaic Life becomes a knowledge layer about a person, owned and governed by that person's legacy members, with many surfaces on top: the existing web app, a 2D browser game, voice, print, and apps other people build. The game is the first new surface and the forcing function that makes the knowledge layer a real product, but it is one client among several, never the platform itself.

The graph already models People, Stories, Events, Objects and Places with AI entity extraction, and the roadmap already includes a workspace for members to confirm or dispute inferred facts. Today that layer is scaffolded and internal. The work in this brief exposes it through a stable, documented contract, adds the two services every surface needs (questions and generated assets), and ships a reference game built only on that contract.

Three things follow from the open-source, permissive, self-hostable intent:

- Anyone can run their own instance and point their own games at it. Nothing in the contract depends on the hosted instance at mosaiclife.me.
- The contract (OpenAPI spec, SDK, world-definition format) is the product boundary. First-party apps get no private shortcuts.
- The hosted instance competes on convenience and community, not on withheld capability.

The thesis to validate, in order: a spatial, playful surface increases both reading and contribution; and the same story data drives materially different experiences without re-modeling. The first is tested by the Memory House reference app; the second by building a second world definition against the same API.

## Principles and non-negotiables

These hold for every surface, first-party or not. The agent should treat a violation as a design defect, not a shortcut.

1. **Everything through the public contract.** The reference game calls the World API like a stranger would. If it needs something the API lacks, the API grows. No direct database, graph or internal-service access from any app.
2. **Knowledge and presentation are separate stores.** The knowledge layer holds claims about a person. App state (room layouts, sprite positions, visit history, quest progress) lives in its own store keyed to graph node IDs and never writes into the graph.
3. **Facts enter only through claim and confirmation.** An app may propose a fact ("this object was kept in the garage"). It lands as a claim with provenance and goes through the same confirm/dispute flow as AI-extracted facts. No app writes a confirmed fact directly.
4. **Consent and roles carry through unchanged.** The creator/admin/advocate/admirer roles, legacy access requests, content-type visibility and the mutual-consent connection model govern every API call. A game sees exactly what the acting member may see in the web app.
5. **Self-host parity.** Every capability in the contract works against a self-hosted instance with no hosted-only dependency. Features that need a managed service (hosted asset generation, multiplayer relay) are pluggable behind an adapter with a local or BYOK path.
6. **Export includes app state.** The signed JSON export grows to include app-layer state and generated assets so ownership stays whole. Cascading deletion covers them too.
7. **Provenance on every node and edge.** Who or what asserted it, when, with what confidence, and its confirmation status. Surfaces render provenance; they never hide it.
8. **Tone is a design constraint.** Mechanics that treat a person's life as a score, a timer or a loot table are out. Discovery, contribution and conversation are the only loops.
9. **License alignment.** The repo currently ships GPLv3. The stated intent is a permissive license for the core, the SDK and the world-definition format. Resolve this before the first external contributor builds on the contract.

## Current state of the repo

As of commit `80d2e05` on `main`, the pieces this direction needs are mostly present but internal, and three are missing outright: a claim model, token auth, and an event path. The table is the starting gap list for the agent's audit.

| Area | What exists today | Gap for this direction |
| --- | --- | --- |
| Graph | `app/adapters/graph_adapter.py` abstract interface (upsert node/edge, connections, path, related stories, raw query) with Neptune (openCypher) and local Gremlin implementations; `graph_factory.py` picks by config. Entities exist only in the graph. | No app-facing read of the graph. Only `GET /api/stories/{id}/graph-context` exposes entities, per story, not per legacy. |
| Facts | `context_facts` (per story, per user; status active/pinned/dismissed) in `models/story_context.py`; `legacy_facts` from conversations in `models/memory.py`. | No claim table with subject/predicate/object, provenance, confidence or member confirmation. Nothing links a fact to a graph node ID. |
| Extraction | `services/entity_extraction.py` (best-effort LLM extraction), `services/ingestion.py`, `services/graph_sync.py`. | Extraction output is not persisted as reviewable claims; it writes edges directly. |
| Prompts | `services/story_prompts.py` serves static templates from `config/prompt_templates.yaml`; `POST /api/prompts/{id}/act` creates a story or a conversation. | Templates are not derived from graph gaps. This is the seed of the question engine, not the engine. |
| Personas | `GET /api/ai/personas` and SSE conversations in `routes/ai.py`; personas in `config/personas.yaml` are biographer, friend, colleague, family. | No legacy-scoped conversation endpoint for apps; no voice (WebSocket endpoints do not exist; voice is design-only in `docs/plans/`). |
| Auth | Signed session cookie, CSRF origin check, Google OIDC and Keycloak in `app/auth/`. Handlers call `require_auth(request)` directly. | No bearer tokens, API keys or scopes. The World API needs a token path and a dependency-based auth that handlers can share. |
| Roles | creator 4, admin 3, advocate 2, admirer 1 in `services/legacy.py`; `check_legacy_access(required_role=...)`; mutation rules in `services/member.py`. | Carry over unchanged; token scopes must be bounded by these. |
| Events | `adapters/events.py` has an `EventPublisher` protocol and a stub `SnsPublisher`; nothing imports it. | No in-process or external event path for `story.created` and similar. |
| Export | `POST /api/users/me/export` in `routes/settings.py`; JSON with legacies, stories, media metadata, memberships; conversations as metadata only. | Add app state and generated-asset references; media binaries still not bundled. |
| Types and SDK | `packages/shared-types` is 16 hand-written lines, unused by `apps/web`. `core-api-rendered.yaml` at the repo root is a rendered OpenAPI document. | Generate a TypeScript SDK from the World API spec; retire or absorb shared-types. |
| Web app | React 18, Vite, TanStack Query, Zustand, TipTap, Radix. Evolve Workspace and Story Evolution are the authoring surfaces. No canvas, game or socket libraries. | A new app package for the House; the engine choice is open. |
| Extensibility design | `docs/architecture/target/PLUGIN-ARCHITECTURE.md` describes out-of-process Python plugins with Module Federation UI remotes, Helm-only, with a `plugin.yaml` manifest. Not implemented. | This brief proposes API-first external apps as the extensibility path. The agent should state whether this supersedes or precedes the Module Federation design. |
| Process | OpenSpec change proposals in `openspec/changes/<name>/` (proposal, design, tasks, spec deltas); design docs as `docs/plans/YYYY-MM-DD-<topic>-design.md`; ADRs in `docs/adr/`. | Use the OpenSpec flow for each phase below. |

## Target architecture

&#91;embedded content: target architecture · 4 layers, one contract boundary\]

Apps, including the first-party web app over time, reach the services and stores only through the World API band. Three services are new (question engine, claims and review, asset generation); personas and Story Evolution already exist and get a legacy-scoped door. The knowledge layer keeps its current stores; app state is a new set of tables inside PostgreSQL, not a new system.

## World API contract (draft)

A versioned, legacy-scoped namespace alongside the existing `/api/*` routes, published as an OpenAPI spec that the SDK is generated from. The agent should treat the shapes below as a starting point and reconcile them with the real schemas in `services/core-api/app/schemas` before proposing endpoints.

**Namespace:** `/api/world/v1/legacies/{legacy_id}/...` with scoped bearer tokens (see Auth below). Existing session-cookie auth keeps working for first-party clients.

| Area | Endpoint | Purpose |
| --- | --- | --- |
| Read | `GET .../world` | Full snapshot: nodes by type (person, place, object, event, story, media), edges, and per-item provenance and confirmation status. Supports `?since=<cursor>` for incremental sync and ETag. |
| Read | `GET .../nodes?type=place&confirmed=true` | Filtered node list with pagination. |
| Read | `GET .../nodes/{node_id}` | One node with its edges, attached stories and media. |
| Read | `GET .../stories/{story_id}` | Story body, media, mentioned nodes, visibility. |
| Write | `POST .../stories` | Create a story draft with provenance `{app_id, member_id}`. Enters the existing authoring and extraction pipeline. |
| Write | `POST .../claims` | Propose a fact: subject, predicate, object, evidence (story or media ref). Lands unconfirmed. |
| Write | `POST .../claims/{claim_id}/confirm` and `/dispute` | Member vote on a claim, respecting role. |
| Write | `POST .../media` | Attach media to a node or story via the existing upload flow (presigned URL). |
| Questions | `GET .../questions?lens=house` | Open questions from the question engine, ranked, with the graph gap each one would fill. |
| Questions | `POST .../questions/{question_id}/answer` | Answer as a story draft, a claim, or a media attachment. |
| Personas | `POST .../personas/{persona}/conversations` | Start a legacy-scoped conversation with SSE streaming, as `routes/ai.py` does today. A voice endpoint follows the voice implementation plan; it is not part of v1. |
| Assets | `POST .../assets/generate` | Request a sprite or tile for a node with a style spec; returns a job id, then an asset URL. Cached per `(node_id, style_hash)`. |
| Events | `GET .../events` (SSE) and app-registered webhooks | `story.created`, `claim.confirmed`, `media.attached`, `member.joined`, `question.answered`. |
| App state | `GET/PUT .../apps/{app_id}/state/{key}` | Per-app, per-legacy JSON documents keyed to node IDs (see App state storage). |

**Auth.** Two token kinds: a member-scoped token (acts as one member, bounded by their role) and an app-scoped read token for public legacies. Tokens carry explicit scopes (`world:read`, `stories:write`, `claims:write`, `state:write`, `assets:generate`). App registration is a simple table at first; OAuth-style consent screens come with third-party support.

**Non-goals for v1.** No raw openCypher or Gremlin passthrough. No cross-legacy queries except through LegacyLink. No bulk export through this API; the existing signed export remains the ownership path.

## Question engine

The question engine is the single most reusable piece in this brief: a service that inspects a legacy's graph for gaps, picks a lens, and produces ranked prompts that any surface can render. The House shows them as empty shelves, a future Map as unlabeled roads, the web app as a list. It is the contribution loop, factored out of any one game.

Inputs: the graph snapshot with confirmation status, the member's role and relationship context, recent activity, and a lens. Output: a ranked list of questions, each with the gap it fills (node or edge to create, claim to resolve), suggested answer types (story, claim, media), and a short rationale for provenance.

Lenses map to the world metaphors from the original brainstorm, because each metaphor elicits a different kind of fact:

| Lens | Elicits | Example question |
| --- | --- | --- |
| house | Objects, daily life, routines | "What was on her kitchen table every morning?" |
| map | Places, residence dates, travel | "Where did he live between the Navy and the move to Ohio?" |
| timeline | Sequence, dates, turning points | "What happened in the year between the wedding and the first child?" |
| constellation | Relationships, introductions, Tribes | "Who introduced them, and how did that person know her?" |
| voice | Sayings, humor, how they spoke | "What did she say when someone was being dramatic?" |

The existing story-prompts feature (static templates in config/prompt\_templates.yaml, served one at a time per user) and Story Evolution's guided persona conversations are the seeds. The agent should evaluate whether the question engine extends `services/core-api/app/services/story_prompts.py` or replaces it, and should keep prompt generation on the lower-cost model tier (summaries and extraction already run on Haiku) with the persona tier reserved for conversation.

## World definition format (draft)

A world definition is a declarative document that maps graph types to representation and interaction, so a Timeline or a Map is a different definition against the same engine rather than a different codebase. It is the first step toward people making their own games without writing one, and it is what the SDK eventually packages. Version it from day one and keep it engine-agnostic: the definition says what a Place looks like and how it is entered; the engine decides how to draw and move.

```yaml
world: memory-house
version: 0.1
display_name: Memory House
lens: house                      # which question-engine lens this world renders
capabilities: [world:read, stories:write, claims:write, state:write, assets:generate]

spaces:                          # containers the player moves through
  - id: room
    from: place                  # graph node type that becomes a space
    filter: { kind: [home, workplace] }
    fallback: life_chapter       # when no Places exist, derive spaces from Events by era
    enter: { shows: stories_set_here }

things:                          # interactable items inside spaces
  - id: keepsake
    from: object
    sprite: { generate: true, style: pixel-32, fallback: generic/keepsake }
    interact: { opens: story_or_media, contribute: claim }
  - id: photo
    from: media
    filter: { type: image }
    sprite: { static: furniture/frame }
    interact: { opens: media_viewer }
  - id: phonograph
    from: media
    filter: { type: audio }
    sprite: { static: furniture/phonograph }

characters:
  - id: biographer
    from: persona
    persona: biographer
    placed_in: room

prompts:                         # how open questions appear
  render_as: empty_slot          # bare shelf, unlabeled door, blank frame
  answer_with: [story, claim, media]

state:                           # what the app persists outside the graph
  per_legacy: [layout, generated_asset_refs]
  per_member: [visited, quest_progress]
```

The engine is a first-party React package (proposed `packages/world-engine`) that loads a definition, pulls the world snapshot through the SDK, resolves sprites, and runs movement and interaction. Definitions live in the repo for first-party worlds and, later, as member-uploaded documents validated against a JSON Schema. The schema is published next to the OpenAPI spec and carries the same permissive license.

## App state storage and data ownership

App state lives in PostgreSQL, in its own tables, keyed to graph node IDs and never merged into the graph. Proposed shape: `app_registrations` (app id, name, owner, scopes, webhook URL), `app_state` (app id, legacy id, member id nullable, key, JSONB value, version, updated at), and `generated_assets` (node id, style hash, storage key, model, prompt hash, created by). Row-level access follows legacy membership exactly as stories do.

Ownership rules that must hold from the first migration:

- The signed JSON export adds an `apps` section with every `app_state` row and `generated_assets` reference for the exporting member's legacies, plus the asset files once media bundling lands.
- Cascading account deletion removes the member's `app_state` rows and their contributions' provenance links. Legacy deletion removes all app state and generated assets for that legacy.
- A self-hosted instance stores generated assets in the same S3-compatible bucket as media, through the existing storage adapter, so no new infrastructure is required to run the House.
- Game state is explicitly reversible: nothing in `app_state` is needed to reconstruct a fact. If every app table were dropped, the knowledge layer would be whole.

## Reference app: Memory House with Casebook (v1 scope)

The House is a top-down 2D home rendered from one legacy's graph, playable by one member at a time, built only on the World API and the world-definition format above. It exists to answer one question: does walking through a space change how people read and contribute? Scope is deliberately narrow so the platform work stays honest.

**In scope for v1**

- Rooms derived from Places of kind home or workplace, with a fallback that derives rooms from life chapters when a legacy has no Places yet.
- Objects rendered as keepsakes; photos as framed pictures; audio as a phonograph; video as a television. Interacting opens the story or media in an overlay that reuses the existing story reader.
- Empty shelves and blank frames driven by the question engine under the house lens. Answering opens the existing Evolve Workspace in an overlay, so authoring and extraction reuse what exists.
- One persona NPC (biographer) placed in a room, opening the existing AI chat. Text only in v1; voice arrives with the voice implementation plan.
- Provenance visible on inspection: who added the object, whether the fact is confirmed, a one-tap confirm or dispute.
- Generated sprites for Objects with a static fallback when generation is unavailable or disabled.
- Server-side layout and visit state through the app-state endpoints, so multiplayer can be added later without a rewrite.

**Out of scope for v1**

- Multiplayer presence, chat or shared cursors.
- Any mechanic that scores, times or rewards beyond progress on open questions.
- Playing as the person, dramatized vignettes, or generated dialogue in the person's voice.
- Places outside the home (that is the Map world, later).

**Engine.** Deferred until the agent has audited the frontend. The candidates are the mature browser 2D engines that embed in a React component; the agent should recommend one based on tilemap support, bundle size against the current Vite build, and how cleanly it isolates from React state. The choice goes in an ADR under `docs/adr/`.

**Location.** Proposed as `apps/house` in the monorepo, consuming `packages/world-engine` and the generated SDK in `packages/sdk`, and sharing auth with `apps/web` through the same session cookie for the first-party deployment.

## Phased plan

&#91;embedded content: phased plan · 5 phases, 4 gates\]

Each phase is one OpenSpec change proposal with a design doc under docs/plans/. Phases 1 and 2 ship behind the existing web app with no visible change to users; the House in phase 3 is the first thing anyone sees. The gate on phase 3 is a measured one: compare stories and claims added per active member for legacies with the House enabled against those without, over a month.

1. **Audit.** Gap analysis of the repo against this brief, a first OpenAPI draft for the World API, the license decision, an engine ADR, and the stance on the Module Federation plugin design. Output is documents, no code.
2. **World API.** Claims table with provenance and member votes; extraction writes claims instead of edges; a scoped-token auth path as a shared FastAPI dependency; legacy-scoped world read and write endpoints; app-state tables; export and deletion extended. SDK generated from the spec into packages/sdk.
3. **Question engine.** Gap detection over the world snapshot, the house lens first, answer flow wired to the existing Evolve Workspace and persona conversations, and SSE events so clients learn when the graph changes. Replace or extend static story prompts.
4. **Memory House.** packages/world-engine and apps/house, the house world definition, sprite generation with a static fallback, built on the SDK alone.
5. **Second world.** A Timeline definition against the same engine and API. Its purpose is to find what the contract and definition format are missing before anyone outside builds on them.

## Open decisions for the agent to surface

These are the questions the phase 0 proposal should answer with options and a recommendation, per the OpenSpec design rules. The brief's lean is noted where there is one.

| Decision | Options | Lean |
| --- | --- | --- |
| World read shape | REST snapshot with filters; GraphQL over the graph; both | REST snapshot first. It is simpler to version, cache and generate an SDK from; GraphQL can be added later as a read-only layer. |
| Where claims live | New Postgres `claims` table mirrored to graph edges; graph as the only store; extend `context_facts` | New Postgres table as the source of truth, graph edges materialized from confirmed claims. Postgres already carries visibility and roles. |
| Token auth | Opaque tokens in a table; JWTs signed by core-api; both | Opaque tokens with scopes, checked by a shared FastAPI dependency. Revocation stays trivial and matches the session model. |
| Extraction output | Keep writing edges directly; write claims only; write claims and auto-confirm above a threshold | Claims only, with a per-legacy auto-confirm threshold that admins can set. |
| Module Federation plugin design | Supersede with API-first apps; keep for in-app UI plugins later; retire | Supersede for now; revisit when a plugin needs to live inside the web app rather than beside it. |
| Engine | Browser 2D engines that embed in React | Agent recommends after audit; the ADR should weigh tilemap support, bundle size and React isolation. |
| Asset generation | Bedrock image model through LiteLLM; BYOK image endpoints; pluggable adapter with both | Pluggable adapter. Hosted default through the existing LiteLLM proxy; self-hosters bring their own. |
| Event delivery | SSE only; SSE plus webhooks; message bus | SSE for clients, webhooks for registered apps, no bus. The stub `SnsPublisher` is not a reason to adopt SNS. |
| World definitions | Repo only; member-uploaded with schema validation; marketplace | Repo only through phase 4; uploads once the schema has survived two worlds. |
| License | Permissive for everything; permissive SDK and formats, GPL core; stay GPL | Owner decision. Stated intent is permissive throughout; the LICENSE file and any CLA or DCO policy need to change together. |
| Multiplayer | Never; design for it, build later; build in v1 | Design for it (server-side app state, no client-only truth), build after the House proves single-player engagement. |

## Suggested opening prompt for the coding agent

Export this doc as Markdown into the repo (proposed path `docs/plans/2026-10-20-platform-direction-brief.md`) so the agent can read it, then open the conversation with something close to this:

```markdown
Read docs/plans/2026-10-20-platform-direction-brief.md in full before doing anything else. It describes a direction, not a spec: Mosaic Life becomes a knowledge layer with many surfaces on top, exposed through a public World API, with a 2D browser game (the Memory House) as the first reference app built only on that API.

Do not write code in this session. I want three outputs:

1. A gap analysis. For each row of the brief's "Current state of the repo" table, confirm or correct it against the code as it stands today, and add anything the table missed. Be specific about file paths. Where the brief and the repo disagree, the repo wins and you should say so.

2. A phase 0 OpenSpec change proposal under openspec/changes/platform-world-api/ following openspec/config.yaml: proposal.md with Why, What Changes, Capabilities, Impact, Non-goals and Open Questions; design.md with one to three options and a recommendation for each decision in the brief's "Open decisions" table; tasks.md for phase 1 (World API) only, each task under 400 LOC with a validation step. Leave phases 2 through 5 as named follow-on changes.

3. A short list of things in the brief you think are wrong or risky, with reasons. I would rather hear it now.

Constraints that are not up for debate: every app goes through the public API, app state never writes into the graph, facts enter only as claims through confirm/dispute, roles and visibility carry through unchanged, and everything must work on a self-hosted instance.
```

After the agent answers, the natural next step is to resolve the open questions in the proposal, then let it execute phase 1 tasks one at a time.
