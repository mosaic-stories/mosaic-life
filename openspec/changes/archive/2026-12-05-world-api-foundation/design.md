## Context

See proposal.md for motivation and [ADR 0003](../../../docs/adr/0003-postgres-knowledge-store.md) for the decisions this design inherits. The state it starts from, checked against the code on `develop`:

- The World API is one file, `app/routes/world_knowledge.py`, with five endpoints: `GET /nodes`, `GET /nodes/{node_id}` and three review POSTs. Each handler calls `require_auth(request)` inline and then `require_knowledge_access`, which returns a `KnowledgeAccess` (user, legacy, role, `can_review`). No route sets an `operation_id`.
- Reads decide visibility in `app/services/knowledge_read.py`: a claim is visible when the caller can read a story that evidences it (`visible_stories_criteria`), and members below `advocate` get `confirmed` claims only. The node listing leaves out the legacy's subject.
- Services commit their own transactions; `get_db` never commits. Knowledge is written in a background task with its own session after a story is indexed (`replace_story_knowledge`), and in the request for review marks and deletions.
- The `updated_at` columns on the `kg_*` tables are not maintained on every change, so timestamps cannot answer "what changed since".
- Autosave is a cheap write at typing frequency ([`story-save-path-performance`](../story-save-path-performance/proposal.md)). Versions and reindexing happen at editing boundaries.
- Server-Sent Events exist only as POST responses for AI streaming: `StreamingResponse`, no heartbeat, no resume, no disconnect handling. The ALB idle timeout is 3600 seconds and nginx does not buffer `/api/`.
- Production runs one core-api task with one uvicorn worker, 0.5 vCPU, and SQLAlchemy's default pool of 5 connections plus 10 overflow. A deploy briefly runs two tasks. The knowledge backfill runs as a separate one-off task.
- Tests run on in-memory SQLite by default and on PostgreSQL when `TEST_DATABASE_URL` is set.
- No OpenAPI document is committed. The docs build generates one for the whole app. Nothing in the repo generates TypeScript from it, and no ETag handling exists on either side.
- There is no JavaScript workspace. `apps/web` has an npm lock file used by its Docker image and compose, and a pnpm lock file used by CI. `packages/shared-types` has no importers.
- In `apps/web`, People & Places uses two paged `/nodes` queries (the main list and the "Marked as not right" group) and patches the query cache by hand for review actions.

Corrections to the brief found here, beyond those in ADR 0003: `core-api-rendered.yaml` is a Helm render, not an OpenAPI document, and stories belong to several legacies through `story_legacies`, so one story change can affect more than one legacy.

Constraints: one `db.t4g.micro` for everything, PRs under 400 LOC, self-host parity, grief-sensitive copy.

## Goals / Non-Goals

**Goals:**

- One read that gives a client a legacy's whole visible world, and a cheap way to keep it current.
- Change signals that respect the same visibility rules as content.
- App state that is useful to a game and cannot damage knowledge.
- A contract that is written down, checked in CI and consumed through a generated client by the web app first.
- Every task group shippable on its own, with the backend landing before anything visible changes.

**Non-Goals:**

- Anything in the proposal's non-goals.
- Changing what the five shipped endpoints return.
- Rewriting the AI streaming endpoints onto the new stream code.

## Decisions

Each decision lists the options considered, with the recommendation first. The owner selected Option A for every decision on 2026-11-29.

### D1: Change log and ordering

Terms used below. The **head** is a legacy's change counter. A **cursor** is a client's position in a legacy's change log.

**Option A (recommended): a per-legacy counter, advanced at commit.**

| Table | Holds | Key constraints |
|---|---|---|
| `world_heads` | `legacy_id`, `version` | Primary key `legacy_id`; cascade on legacy delete |
| `world_changes` | `legacy_id`, `version`, `kind`, `ref_type`, `ref_id`, `ref_key`, `audience_user_id`, `occurred_at` | Index `(legacy_id, version)`; cascade on legacy and user delete |

A row says what kind of thing changed and which one (`ref_type` is `node`, `claim`, `story`, `user`, `legacy`, `member` or `state`). It holds no content and no actor, so there is nothing in it to hide or to scrub when an account is deleted. `audience_user_id` is set only for changes one member alone may ever see (their private app state, their own membership).

Code that makes a change calls one function to note it on the database session. When the session commits, a hook advances the head of each affected legacy by one, in legacy-id order, and writes the noted rows with that version, inside the same transaction. The head row's lock is held only for the instant of commit. Readers therefore never see version 6 before version 5, never see a gap, and a rolled-back change leaves no row.

**Option B: one global sequence plus an advisory lock per legacy**, taken when the change is noted, as `replace_story_knowledge` already does. Same guarantee, but the lock is held for the whole transaction, and a story in two legacies can take the locks in either order.

**Option C: one global sequence, with readers skipping rows from transactions still in flight** (a transaction-id watermark). No locks at all. Cursors would be tied to one database cluster's transaction counter and break on dump and restore, which self-hosters do.

The log is not pruned in this change. A cursor older than the oldest row is answered with a full snapshot, so pruning can be added later without a contract change.

### D2: Capturing changes

**Option A (recommended): explicit calls in the services, with a test tripwire.** Each write path notes its change next to the write:

| Area | Functions |
|---|---|
| Knowledge | `replace_story_knowledge` (each entity and claim created, changed or removed), `remove_story_knowledge`, `set_claim_vote`, the status recalculation in `delete_user_account` |
| Stories | `create_story`, `evolve_conversation`, `_act_write_story`, `update_story` (title, visibility, legacy associations), `accept_session`, `restore_version`, `approve_draft`, `delete_story`, `discard_active_session`, and the stories removed by cascade in `delete_user_account` |
| Membership and people | `accept_invitation`, `approve_request`, `change_member_role`, `remove_member`, `leave_legacy`, `update_legacy`, and display-name changes in `update_profile` (`profile.py`) and `update_user_profile` (`settings.py`) |
| App state | every write and delete |

Two rules keep the log useful:

- A content-only autosave notes nothing. Story content is not in the snapshot, and autosave runs at typing frequency. Content changes are noted at version boundaries, where reindexing already happens.
- When a story's visibility, status or legacy associations change, or it is deleted, a change is also noted for every claim and entity that story evidences. This is what lets a sync hand a member the claims that just became visible to them.

The tripwire runs in the test suite only: a session listener watches writes to the tracked models and fails the test if a commit touching them noted no change for that legacy. Bulk statements are invisible to it, so the paths that use them get direct tests.

**Option B: PostgreSQL triggers** on the source tables. Nothing can forget to call them, and they catch cascades. They cannot run on the SQLite test database, they move visibility-adjacent logic into migration SQL, and every edit to them is a new migration.

**Option C: capture automatically from ORM flush events.** Misses bulk statements and database cascades, which five of the write paths above use. Partial coverage that looks complete is worse than explicit calls.

### D3: Snapshot shape

**Option A (recommended): flat collections that refer to each other by identifier.**

`GET /api/world/v1/legacies/{legacy_id}/world`

| Field | Contents |
|---|---|
| `mode` | `full` or `delta` |
| `cursor` | The caller's position, opaque |
| `legacy` | `id`, `name`, `subject_node_id` (null until the subject appears in a visible claim) |
| `viewer` | `role`, `can_review` |
| `nodes` | `id`, `type`, `name`, `created_at` |
| `claims` | `id`, `subject_node_id`, `predicate`, `object_node_id` or `object_value`, `qualifier`, `status`, `source` (kind, model, confidence, time, asserting user), `evidence` (story id and role), `confirmed_by` (user ids), `my_mark` |
| `stories` | `id`, `title`, `author_id`, `visibility`, `status`, `created_at` |
| `users` | `id`, `name` for every user the items above refer to |

An edge is a claim whose object is an entity, as in the storage model, so there is no separate edge list. Visibility is the first slice's rule applied to the whole legacy: a claim needs readable evidence, an entity needs a visible claim that names it as subject or object, a story must be readable under `story-access`. Unlike the node listing, the legacy's subject is included once a visible claim refers to it, because relationship claims point at it.

`disputed` claims are left out unless the caller passes `include=disputed` and can review. A client that forgets the parameter cannot show a disputed detail by accident.

The response is not paged. ADR 0003 sizes a legacy at hundreds to low thousands of entities.

**Option B: entities with their claims nested**, reusing the `/nodes` response shape. Least change for the web section, but a claim between two entities appears under one of them only, story titles repeat inside every claim, and a one-claim change resends the whole entity.

### D4: Incremental sync

**Option A (recommended): resolve at read time and return the list of what is still visible.**

`GET .../world?since=<cursor>` answers with `mode: delta`. Its collections hold the current form of each item named in the change log after the cursor, if the caller can see it now. A fifth field, `present`, lists the identifiers of everything the caller can currently see. The client updates the items it was sent and drops anything it holds that is not in `present`.

Because the answer is computed from what the caller can see now, it carries no trace of items they cannot see or never saw. A deleted item and a hidden item look the same: absent.

The server answers with `mode: full` instead when the cursor is unreadable, belongs to another user or legacy, is older than the log, was issued with a different `include`, or when the caller's own membership changed after it. The SDK adds one safety net: if `present` names an item the client does not hold, it fetches a full snapshot. Correctness of a client therefore never depends on D2 having caught every write.

**Option B: a list of removed identifiers.** Smaller responses, but a removal entry for a claim the caller never saw tells them a hidden claim existed.

**Option C: no `since`; conditional requests and a full refetch.** Enough at today's sizes and the least code. ADR 0003 puts incremental sync in this change, and Option A adds little on top of the snapshot query, so this is the fallback if the change needs to shrink.

### D5: Change signals and visibility

This is the proposal's Open Question 1.

**Option A (recommended): nothing observable changes for a caller unless something they can see changed.** Three mechanisms:

- **Cursor.** Encrypted with a key derived from the session secret (Fernet, from the `cryptography` package already in the lock file). It carries the legacy, the user, the version and the `include` setting. A caller cannot read a counter out of it. Rotating the session secret invalidates cursors, which costs each client one full snapshot.
- **ETag.** A digest of the collections the caller would receive, not of the legacy's version. A conditional request whose view is unchanged answers 304 no matter what else happened in the legacy. The tag is weak (`W/"..."`) so that a compressing proxy does not invalidate it.
- **Stream.** Each subscriber's view is evaluated separately (D6).

The cost is that a 304 still runs the snapshot query, and each wake-up runs one per subscriber. At a few thousand rows per legacy that is milliseconds.

**Option B: readable versions and a shared wake-up.** The cursor is the version number, the ETag is the version plus the caller, and every stream wakes on every change. A 304 costs one row read. A member can count changes they cannot see.

### D6: Event delivery

`GET /api/world/v1/legacies/{legacy_id}/events` answers `text/event-stream`. Each event carries a fresh cursor as its `id`, a name, and a reference:

| Event | Sent when | Data |
|---|---|---|
| `story.created`, `story.updated` | A story the subscriber can read appeared or changed | `ref` (story) |
| `claim.proposed`, `claim.confirmed`, `claim.disputed` | A claim the subscriber can see appeared or changed status | `ref` (claim) |
| `state.updated` | An app-state document the subscriber can read was written or removed | `ref` (app, scope, key) |
| `sync` | The subscriber's view changed in a way no visible reference describes: something left their view, or their own access changed | none |

After a wake-up the server computes the subscriber's view digest (the ETag from D5). If it is unchanged, nothing is sent. If it changed, the server sends a typed event for each change after the subscriber's cursor whose reference they can see, up to 20, and a single `sync` when there are more or none. A client that only wants to stay current treats every event as "sync now".

Mechanics, all backed by settings:

- No database session is held between wake-ups.
- A heartbeat comment every 25 seconds.
- The server ends each stream after 10 minutes with a reconnect hint. The browser reconnects and sends `Last-Event-ID`, which re-runs session and membership checks. Membership is also re-checked at every wake-up, and a member who was removed gets their stream closed.
- At most 4 streams per user and 200 per process; beyond that the request answers 429.
- `WORLD_EVENTS_ENABLED=false` makes the endpoint answer 503. The SDK then syncs when the tab regains focus.

**Option A (recommended): poll the heads.** One task per process reads `world_heads` for the legacies that have subscribers, every 2 seconds, only while a stream is open. It works across processes, on SQLite in tests, and on any self-hosted PostgreSQL. Two seconds is small next to the time extraction takes after a save.

**Option B: `LISTEN`/`NOTIFY`.** Instant, but needs a dedicated connection per process out of a pool of fifteen, plus reconnect handling, and cannot run on SQLite.

**Option C: an in-process signal from the commit hook.** Instant and free, and blind to changes committed by another process: the second task during a deploy and the backfill task.

### D7: App state

**Option A (recommended): two tables in the default schema, two explicit scopes.**

| Table | Holds | Key constraints |
|---|---|---|
| `app_registrations` | `id` (a slug), `name` | Seeded with `web` |
| `app_state` | `app_id`, `legacy_id`, `user_id` (null for shared), `key`, `value` JSONB, `version`, `updated_by_user_id` | Unique `(app_id, legacy_id, key)` where `user_id` is null; unique `(app_id, legacy_id, user_id, key)` otherwise; cascade on legacy and user delete; `updated_by_user_id` set null on user delete |

| Method and path (under `/api/world/v1/legacies/{legacy_id}/apps/{app_id}/state`) | Does |
|---|---|
| `GET /` | Lists the documents the caller may read: scope, key, version, time. No values |
| `GET /shared/{key}`, `GET /me/{key}` | One document with its version as the ETag |
| `PUT /shared/{key}`, `PUT /me/{key}` | Creates or replaces. `If-Match` with a version refuses a stale write (412). `If-None-Match: *` creates only |
| `DELETE /shared/{key}`, `DELETE /me/{key}` | Removes |

Any member reads shared documents. Writing them needs the role from Open Question 4. A member reads and writes only their own `me` documents. An unregistered app answers 404. A document is at most 64 KiB and an app holds at most 100 documents per legacy and scope owner.

The server never interprets a value. No foreign key runs between these tables and the `kg_*` tables in either direction, and a test asserts it. Until tokens exist the app id is a namespace, not a security boundary; the boundary is the member.

Export: `apps` holds the user's own documents in every legacy and the shared documents of legacies they created. Deletion follows the cascades above.

ADR 0003 decision 7 says app state "lives in its own schema". This option reads that as its own tables, which is how the brief put it, and the owner confirmed that reading on 2026-11-29. Option B is the literal reading.

**Option B: a separate PostgreSQL schema, `apps`.** A harder wall, and "drop every app table" becomes one statement. Nothing else in the repo uses a second schema, Alembic needs configuring for it, and SQLite has no schemas, so the default test database would need a translation layer.

**Option C: no registry; any well-formed app id is accepted.** Less to build. Typos create namespaces, and the tokens change needs the table anyway.

### D8: Contract and SDK

Three parts with no real alternatives, then two choices.

- **One access dependency.** A FastAPI dependency resolves session, legacy membership and role into the access object every World route receives, replacing the inline calls. Behavior is unchanged. Tokens attach here later.
- **Operation names.** Every World route gets an explicit `operation_id` (`getWorld`, `streamEvents`, `listNodes`, `getNode`, `confirmClaim`, `disputeClaim`, `withdrawClaimMark`, `listAppState`, `getSharedState`, and so on), because FastAPI's generated ids would become the SDK's function names.
- **The document.** A script builds an OpenAPI document from the World routes only and writes `contracts/world-v1.openapi.json`, version `0.x`, still marked experimental. `just world-openapi` regenerates it. CI regenerates it and the client types and fails on any difference.

**Generator. Option A (recommended): `openapi-typescript` for types with `openapi-fetch` as the client.** Only type declarations are generated, the runtime is a few kilobytes, and a contract change shows up as a small diff. **Option B: `@hey-api/openapi-ts`**, which generates a function per operation and can generate TanStack Query hooks; more generated code to review on every change. **Option C: generated types with a hand-written client** on `lib/api/client.ts`, which cannot send request headers today and would need that added for `If-None-Match` and `If-Match`. Versions are pinned at implementation time.

**Location** is the proposal's Open Question 5. **Option A (recommended): `apps/web/src/sdk/world/`**, a directory that imports nothing from the rest of the app and is the only code allowed to name a `/api/world` path, enforced by a lint rule. Moving it to `packages/sdk` later is a directory move plus the workspace setup the House needs regardless. **Option B: `packages/sdk` now.** That needs a root workspace, the web image built from the repo root instead of `apps/web`, a compose mount, and one package manager instead of the two in use.

The SDK has three hand-written parts on top of the generated types: a snapshot store (load, sync, apply a delta, the safety net from D4), a stream subscription (the browser's `EventSource`, paused while the tab is hidden, falling back to sync on focus when the stream is refused), and app-state helpers that send the version precondition. `EventSource` cannot read a failed response's status, so on error the subscription makes one sync call and stops for good on 401 or 403.

### D9: How the web app consumes it

This is the proposal's Open Question 6.

**Option A (recommended): People & Places reads the snapshot store.** One query holds the snapshot under `['world', legacyId]`, requested with `include=disputed` for reviewers. The section derives its groups and the "Marked as not right" group from it. "Show more" stays and pages on the client. Stream events trigger a sync that updates the query data. Review actions patch the snapshot optimistically with the same undo and retry behavior as today, and a sync that arrives while a mark is being saved does not overwrite it. This replaces `hooks/useKnowledge.ts`, `hooks/knowledgeCache.ts`, the cache handling in `hooks/useKnowledgeReview.ts` and `api/knowledge.ts`, and their tests.

**Option B: keep paging `/nodes`; stream events invalidate the queries.** About a tenth of the web change. The snapshot, sync and the store then have no consumer until the Memory House, two changes away.

### Web app

| Screen | Effect of this change |
|---|---|
| Legacy page, People & Places | Loads once through the SDK. Details gathered from a newly saved story, and other members' reviews, appear without a reload. With Open Question 3 (a), details gathered since the member last opened the section show a "New" label |
| Legacy page, other sections | None |
| Story editor and Evolve Workspace | None |
| Settings, data export | No UI change. The file gains an `apps` section |

The stream is open only while People & Places is mounted and the tab is visible.

The "New" label uses one private document: app `web`, key `details.last-seen`, value a timestamp. On opening the section the web app reads it, labels entities created after it, and writes the current time. A first visit labels nothing. There is no count and nothing on the tab, in keeping with the section's calm-presentation rule. An entity that existed earlier and only now became visible to the member is not labelled; tracking that would mean storing every identifier a member has seen.

### Observability

- Spans: `world.changes.append` (`legacy_id`, `rows`, `version`), `world.snapshot.read` (`legacy_id`, `mode` of `full`, `delta` or `not_modified`, item counts), `world.events.stream` (`legacy_id`, `duration_s`, `events_sent`, `close_reason`), `world.state.read`, `world.state.write` (`app_id`, `scope`, `outcome`).
- Metrics: `core_api_world_changes_total{kind}`, `core_api_world_snapshot_duration_seconds{mode}`, `core_api_world_snapshot_bytes`, `core_api_world_event_streams` (gauge), `core_api_world_events_sent_total{event}`, `core_api_world_stream_refusals_total{reason}`, `core_api_world_state_writes_total{scope,outcome}`.
- Log events: `world.changes.appended`, `world.snapshot.served`, `world.events.opened`, `world.events.closed`, `world.state.written`, each with `legacy_id` and `user_id` where there is one. Log lines never include a document's value.

## Risks / Trade-offs

- [A write path does not note its change, so open clients go stale] → A full snapshot and its ETag never read the log. The SDK syncs on focus and on every reconnect, and falls back to a full fetch on an unknown identifier. The tripwire and per-path tests cover the known paths.
- [Per-subscriber filtering loads a micro database] → Wake-ups are coalesced to one per 2 seconds, streams are capped, and the snapshot query duration is a metric. Option B of D5 is the fallback.
- [Long-lived streams exhaust the connection pool or the single task] → No session is held between wake-ups, lifetimes are bounded, counts are capped, and the flag turns streams off without a deploy of the web app.
- [A deploy drops every stream] → The browser reconnects and resumes from its last cursor.
- [A closed tab leaves its stream running] → The existing AI streams do not detect disconnects. The new stream checks at every heartbeat, and the compose verification confirms a closed tab frees its slot.
- [Account deletion removes stories by database cascade, bypassing the service hooks] → `delete_user_account` notes the removals before deleting, with a test.
- [The commit hook misbehaves under the async session] → Tested first, in task group 1, on both databases. The fallback is a commit helper that services call in place of `db.commit()`.
- [The snapshot grows large] → Neither nginx nor core-api compresses responses today. Size is a metric; compressing JSON at nginx is the first lever and paging the second.
- [Rewriting a section shipped a week ago regresses review] → The existing component and Playwright scenarios are ported, not rewritten, and must pass unchanged in behavior.
- [Local development over HTTP/1.1 allows six connections per origin] → The stream closes while the tab is hidden.
- [The contract is frozen too early] → Every operation stays marked experimental and the document is versioned `0.x`.
- [Overlap with `story-save-path-performance`] → Its code lands before task group 3.

## Migration Plan

1. Ship the change log tables and the recording hook. Nothing reads them yet. Legacies start at version 0 with no rows, and there is no backfill.
2. Ship recording in the write paths, one area per PR.
3. Ship the access dependency, operation names and the committed document. No behavior change.
4. Ship the snapshot, then conditional requests and cursors, then incremental sync.
5. Ship the stream with `WORLD_EVENTS_ENABLED` false in staging and production; turn it on in staging and watch stream counts and database connections.
6. Ship app state, then its export and deletion handling.
7. Ship the SDK, then the web section on the snapshot, then live updates and the "New" label.
8. Turn the stream on in production after the staging check.

**Rollback:** `WORLD_EVENTS_ENABLED=false` stops streams; the web section keeps working and syncs on focus. The web section can be reverted independently because the `/nodes` endpoints stay. The schema can remain in place. `alembic downgrade` by two revisions drops the four tables, which discards app state and the change log; knowledge is untouched.

## Open Questions

Deferrable; none changes the specs or the task breakdown.

- When should the change log be pruned, and by what (age or row count)?
- Should `GET /nodes` and `GET /nodes/{node_id}` be retired once nothing reads them, or kept for clients that want paging?
- `packages/shared-types` has no importers. Remove it when the workspace is set up, or sooner?
- Should the World API document be rendered on the docs site next to the full API reference?
