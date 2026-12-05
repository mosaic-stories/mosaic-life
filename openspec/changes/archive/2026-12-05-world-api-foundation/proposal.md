## Why

The first slice ([`knowledge-layer-postgres`](../archive/2026-11-29-knowledge-layer-postgres/proposal.md)) put a legacy's knowledge in PostgreSQL and gave members a place to review it. An app can still only page through entities. It cannot read a legacy as a whole, cannot learn that something changed, has nowhere to keep its own state, and has no generated client. The question engine and the Memory House both need those four things. This change is item 2 in [ADR 0003](../../../docs/adr/0003-postgres-knowledge-store.md#follow-on-changes), "World API foundation", and it follows the [Platform Direction Brief](../../../docs/design/2026-10-platform-direction/brief.md) as corrected by that ADR.

## What Changes

- **Legacy snapshot.** One request returns everything the caller may see about a legacy: its entities, its claims with provenance and review status, summaries of its stories, and the people those items refer to. The response supports conditional requests, so an unchanged view costs no download.
- **Incremental sync.** A client that already holds a snapshot asks for what changed since its last read and receives only the changed items, plus the list of items that are still visible so it can drop the rest.
- **Change log.** Every change that affects a legacy's snapshot is recorded in PostgreSQL in the same transaction as the change itself. The log drives incremental sync and events. No SNS or SQS (ADR 0003 decision 9).
- **Event stream.** A member can hold a Server-Sent Events connection for a legacy and be told when their view of it changed. The stream resumes after a dropped connection.
- **No signal about hidden things.** A caller is never told that something changed unless something they can see changed. This extends the visibility rule in `legacy-knowledge` from content to change signals (Open Question 1).
- **App state.** An app keeps JSON documents per legacy, either shared by the legacy's members or private to one member. Writes are versioned. App state never writes into knowledge tables, is included in the data export, and is removed with the legacy or the account. A small registry of apps starts with one entry, `web`.
- **Contract and SDK.** The World API gets stable operation names, its own committed OpenAPI document with a drift check in CI, and a TypeScript client generated from that document. All World routes share one access check, which is where bearer tokens will attach later.
- **Web app.** People & Places reads the snapshot through the SDK and stays current without a reload. Details gathered since the member's last visit carry a quiet "New" label (Open Question 3). The data export gains an `apps` section. No other screen changes.

The five endpoints shipped in the first slice keep their paths and behavior. Nothing here is breaking.

## Capabilities

### New Capabilities

- `world-snapshot`: the whole-legacy read. What it contains, who sees what, conditional requests, incremental sync, and the rule that hidden changes are never signalled.
- `world-events`: the per-legacy change stream. Which events exist, who receives them, how a client resumes, and the limits that protect the service.
- `app-state`: per-app documents for a legacy. Scopes, permissions, versioned writes, limits, separation from knowledge, export and deletion.
- `world-contract`: the published OpenAPI document for the World API, its stable operation names and experimental marking, the generated TypeScript client, and the rule that the web app reaches the World API only through that client.

### Modified Capabilities

- `legacy-knowledge-review`: two added requirements. The section stays current without a reload, and newly gathered details are marked for the member who has not seen them yet.

`legacy-knowledge` is not modified. Its visibility and review rules are applied by the new reads unchanged.

## Non-goals

- Bearer tokens, scopes, OAuth-style consent, webhooks and an edge layer. Deferred until an outside app is planned (ADR 0003 decision 8). First-party clients keep the session cookie.
- Writing through the World API beyond review marks and app state: creating stories, members proposing their own claims, attaching media. Claim writes arrive with the question engine's answer flow.
- Reading story bodies or media files through the World API. The snapshot carries story summaries and the web app keeps its existing story pages. These reads join with the Memory House, their first consumer.
- Question endpoints, the legacy-scoped persona door, asset generation, world definitions, multiplayer presence.
- Showing the snapshot or the stream to people who are not members, and including stories shared from linked legacies.
- A JavaScript workspace or a separately built `packages/sdk` (Open Question 5), publishing the SDK to a registry, and the license decision in the brief's principle 9.
- Moving other web features or other `/api/*` routes onto the SDK.
- A jobs table, and a retention policy for the change log.
- Retiring `GET /nodes` and `GET /nodes/{node_id}`.

## Open Questions

All resolved by owner decision on 2026-11-29, taking the recommended option in each case. No questions outstanding. The options considered are kept for the record.

1. **May a member learn that something changed which they cannot see?** One member's `personal` story produces claims that other members never see. The question is whether those members may notice that *something* happened.
   - (a) No. Cursors are unreadable, the ETag is computed from what the caller can see, and each stream is filtered for its subscriber. Costs one visibility query per subscriber per burst of changes.
   - (b) Timing only. Every member's stream wakes on any change in the legacy and version numbers are readable, so a member can count hidden changes but not see them. Less code and cheaper reads.
   → Decision: **(a)** A caller is never told that something changed unless something they can see changed.
2. **Does the snapshot carry media in this change?**
   - (a) No. Media joins the snapshot with the Memory House, which is the first client that draws it. Adding a collection later does not break clients.
   - (b) Yes. One more collection and change recording on about ten media write paths, with no consumer until the House.
   → Decision: **(a)** No media in the snapshot in this change; it joins with the Memory House.
3. **What is the first visible use of app state in the web app?**
   - (a) A "New" label on details gathered since the member last opened People & Places. No counts, no badge on the tab. It gives app state a real consumer before the House.
   - (b) Nothing visible. App state ships with API tests only.
   → Decision: **(a)** A "New" label on details gathered since the member's last visit, with no counts.
4. **Who may change a legacy's shared app state?** Every member can read it and can write their own private documents.
   - (a) `advocate` and above, matching who can contribute stories and review.
   - (b) `admin` and `creator` only.
   - (c) Every member.
   → Decision: **(a)** `advocate` and above write shared app state.
5. **Where does the SDK live for now?** The brief says `packages/sdk`. The repo has no JavaScript workspace, the web image builds from `apps/web` alone, and CI installs with pnpm while the image and compose install with npm.
   - (a) A self-contained generated module inside `apps/web`, moved to `packages/sdk` when `apps/house` creates the second consumer and a workspace is needed anyway.
   - (b) `packages/sdk` now, with the workspace, Docker build context, compose and CI changes in this change.
   → Decision: **(a)** The SDK lives inside `apps/web` for now and moves to `packages/sdk` with the Memory House.
6. **Does People & Places move onto the snapshot?** (design D9)
   - (a) Yes. The section loads the snapshot and applies incremental sync, so the new reads have a real client. This rewrites the hooks and cache helpers shipped in the first slice.
   - (b) No. The section keeps paging `/nodes` and only refetches when the stream signals. The snapshot then has no consumer until the House.
   → Decision: **(a)** People & Places moves onto the snapshot, so the web app exercises the contract first (ADR 0003 decision 6).
7. **Design decisions D1 to D4 and D6 to D8 in design.md** each list options and a recommendation.
   → Decision: **Option A for each** (per-legacy counter advanced at commit, explicit change recording with a test tripwire, flat snapshot collections, sync resolved at read time with the list of visible identifiers, polling for event delivery, app-state tables in the default schema with a registry, `openapi-typescript` with `openapi-fetch`). This includes reading ADR 0003's "own schema" for app state as its own tables (D7).

## Impact

**Backend** (`services/core-api`)
- Two Alembic revisions. The first adds `world_heads` and `world_changes`. The second adds `app_registrations` and `app_state`.
- New `app/services/world_changes.py` (recording), `world_snapshot.py` (snapshot and sync), `world_events.py` (stream), `app_state.py`.
- Change recording added to the write paths in `app/services/knowledge.py`, `story.py`, `story_evolution.py`, `story_version.py`, `story_prompts.py`, `ai.py`, `member.py`, `invitation.py`, `legacy_access_request.py`, `legacy.py`, `profile.py` and `settings.py` (design D2 lists the functions).
- `app/routes/world_knowledge.py` moves to a shared access dependency and gains operation names. New route modules for the snapshot, events and app state.
- `app/services/settings.py`: export gains `apps`.
- `app/config/settings.py`: `WORLD_EVENTS_ENABLED`. `pyproject.toml`: `cryptography` becomes a direct dependency (it is already in the lock file through `authlib`).

**Frontend** (`apps/web`)
- New `src/sdk/world/` (generated types, client, snapshot store, stream subscription). Two small dependencies for the generated client, added to both lock files.
- `src/features/knowledge/`: hooks and cache helpers replaced by selectors over the snapshot; `api/knowledge.ts` removed.
- Tests and the Playwright spec for People & Places ported.

**Repository and CI**
- New `contracts/world-v1.openapi.json`, a `just` recipe to regenerate it, and a CI job that fails when the document or the generated types are stale.
- `infra/config/runtime-env/{prod,staging}.yaml` and `infra/cdk/lib/config/runtime-env.ts`: the new flag.
- Removes `core-api-rendered.yaml` at the repo root. The brief calls it an OpenAPI document; it is a Helm render from the EKS deployment, last changed in November 2025.

**In-flight work**: [`story-save-path-performance`](../story-save-path-performance/proposal.md) edits the same story save functions. Its code tasks are checked off and only its history-collapse migration and documentation tasks remain open; task 3.1 here confirms that code is merged before the story write paths are touched.

**Cost**: no new infrastructure. Open streams hold no database connection between wake-ups.
