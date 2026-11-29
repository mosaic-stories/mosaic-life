Each group below is sized to land as one PR (< 400 LOC) and carries its own tests. Groups are ordered by dependency. Groups 1 to 15 ship with no visible change to users; group 16 changes how People & Places loads and group 17 adds the first visible behavior. Items marked "per Qn" refer to the proposal's open questions, all decided by the owner on 2026-11-29: no signal about hidden changes (Q1), no media in the snapshot (Q2), the "New" label (Q3), shared app state writable by `advocate` and above (Q4), the SDK inside `apps/web` (Q5), People & Places on the snapshot (Q6), and Option A for each design decision (Q7).

## 1. Change log schema and recording (PR 1)

- [x] 1.1 Add SQLAlchemy models `WorldHead` and `WorldChange` (design D1) in `app/models/world.py` and register them in `app/models/__init__.py`; verify `just typecheck-backend` passes
- [x] 1.2 Write the Alembic revision for `world_heads` and `world_changes` with the cascades and index in D1; verify `alembic upgrade head`, `downgrade -1`, `upgrade head` round-trips on the compose database
- [x] 1.3 Create `app/services/world_changes.py` with the function that notes a change on a session and the commit hook that advances each affected legacy's head in legacy-id order and writes the rows; attach the hook where the session factory is built in `app/database.py` so request and background sessions both get it; verify with tests that a commit writes the rows with one version per legacy, a rollback writes none, and a commit touching two legacies advances both
- [x] 1.4 Add a PostgreSQL-only test (skipped without `TEST_DATABASE_URL`) with two concurrent writers on one legacy and a reader polling the log; verify the reader never observes a version before all lower versions
- [x] 1.5 Add the test tripwire from D2 as an opt-in fixture: a session listener that fails a test when a commit touches a tracked model without a noted change for that legacy; verify with one test that trips it and one that satisfies it
- [x] 1.6 Add the `world.changes.append` span, `core_api_world_changes_total{kind}` and the `world.changes.appended` log event; verify a test asserts the counter increments
- [x] 1.7 Gate: `just validate-backend` and `uv run pytest` pass

## 2. Record knowledge changes (PR 2)

- [x] 2.1 In `app/services/knowledge.py`, note a change for every entity and claim that `replace_story_knowledge` creates, changes (name, qualifier, confidence, evidence set) or removes in its orphan sweep; verify with a stubbed extraction that a second story naming the same person notes the claim whose evidence grew and no unchanged claim
- [x] 2.2 Note changes in `remove_story_knowledge` for each claim that lost evidence and each claim or entity removed; verify with a test
- [x] 2.3 Note the claim change in `set_claim_vote` with the kind that matches the resulting status (`claim.confirmed`, `claim.disputed`, or a plain change on withdrawal); verify with the table of standing marks used by the existing status tests
- [x] 2.4 Note the claims recalculated in `delete_user_account`; verify with the existing account-deletion test extended to read the log
- [x] 2.5 Enable the tripwire for the `kg_*` models across the knowledge test modules; verify the suite passes with it on
- [x] 2.6 Gate: `just validate-backend` and `uv run pytest` pass

## 3. Record story changes: create, update, delete (PR 3)

- [x] 3.1 Confirm the code tasks of `story-save-path-performance` are merged; if not, stop and raise it, because this group edits the same functions
- [x] 3.2 Note `story.created` in `create_story`, `evolve_conversation` (`app/services/ai.py`) and `_act_write_story` (`app/services/story_prompts.py`) for each associated legacy; verify with tests that a story in two legacies notes one change in each
- [x] 3.3 In `update_story`, note `story.updated` when title, visibility or legacy associations change and note nothing for a content-only save; verify both with tests
- [x] 3.4 Add the fan-out rule from D2: when a story's visibility or associations change, also note every claim and entity that story evidences in each affected legacy; verify with a test that changing a story from `personal` to `private` notes its claims
- [x] 3.5 Note `story.removed` and the fan-out in `delete_story` before the row is deleted; verify with a test
- [x] 3.6 Enable the tripwire for `Story` and `StoryLegacy` in the story service tests; verify the suite passes with it on
- [x] 3.7 Gate: `just validate-backend` and `uv run pytest` pass

## 4. Record story changes: evolution, versions, account deletion (PR 4)

- [x] 4.1 Note `story.updated` with fan-out in `accept_session` (draft to published) and `story.removed` in `discard_active_session` when it deletes a draft story; verify with tests
- [x] 4.2 Note `story.updated` in `restore_version` and `approve_draft` when the story's title or content changes, placing the call so the commit in `app/routes/story_version.py` carries it; verify with route tests that read the log
- [x] 4.3 In `delete_user_account`, note `story.removed` with fan-out for every story the user authored, and note the membership change for each legacy they belong to, before the user row is deleted; verify with a test that another member's sync position sees the removals
- [x] 4.4 Gate: `just validate-backend` and `uv run pytest` pass

## 5. Record membership, legacy and profile changes (PR 5)

- [x] 5.1 Note a membership change, addressed to the affected member, in `accept_invitation`, `approve_request`, `change_member_role`, `remove_member` and `leave_legacy`; verify one test per path
- [x] 5.2 Note a legacy change in `update_legacy` when the name changes; verify with a test
- [x] 5.3 Note a user change in each legacy the user belongs to when `update_profile` (`app/services/profile.py`) or `update_user_profile` (`app/services/settings.py`) changes their display name; verify with a test covering a user in two legacies
- [x] 5.4 Enable the tripwire for `LegacyMember` and `Legacy` in the member and legacy service tests; verify the suite passes with it on
- [x] 5.5 Gate: `just validate-backend` and `uv run pytest` pass

## 6. Contract groundwork (PR 6)

- [x] 6.1 Add the shared access dependency (design D8) in `app/routes/world_deps.py` returning the access object, and move the five handlers in `app/routes/world_knowledge.py` onto it; verify the existing World API tests pass unchanged
- [x] 6.2 Add tests from the `world-contract` spec: every World operation answers 401 without a session and the same 403 for a non-member and for a legacy that does not exist
- [x] 6.3 Set an explicit `operation_id` on each of the five routes; verify a test asserts the names and that renaming a handler function does not change them
- [x] 6.4 Add `scripts/generate_world_openapi.py`, which builds the document from the World routes only, and a `just world-openapi` recipe that writes `contracts/world-v1.openapi.json`; verify the document contains only `/api/world/v1` paths, each marked experimental
- [x] 6.5 Add a CI job that regenerates the document and fails on a difference; verify by changing a response field locally and seeing the check fail
- [x] 6.6 Remove `core-api-rendered.yaml` from the repo root; verify `grep -rn "core-api-rendered" .` finds no remaining reference outside the brief
- [x] 6.7 Gate: `just validate-backend` and `uv run pytest` pass

## 7. Snapshot read (PR 7)

- [x] 7.1 Add Pydantic schemas for the snapshot (design D3) in `app/schemas/world.py`; verify schema unit tests
- [x] 7.2 Implement the full snapshot query in `app/services/world_snapshot.py`, reusing the evidence and status rules in `knowledge_read.py` and `visible_stories_criteria`, including the subject once a visible claim refers to it and the referenced users; verify query tests against seeded rows
- [x] 7.3 Add `GET /world` with `include=disputed` honored for reviewers only, in `app/routes/world_snapshot.py`, and register the router; verify the endpoint appears in the regenerated document
- [x] 7.4 Add the visibility matrix from the `world-snapshot` spec: claim from a `personal` story, another author's draft, `admirer` sees confirmed only, disputed on request, non-member refused, and every reference resolves inside the response; verify every scenario passes
- [x] 7.5 Add the `world.snapshot.read` span, `core_api_world_snapshot_duration_seconds{mode}`, `core_api_world_snapshot_bytes` and the `world.snapshot.served` log event; verify a test asserts they are emitted
- [x] 7.6 Gate: `just validate-backend` and `uv run pytest` pass

## 8. Conditional requests and cursors (PR 8)

- [x] 8.1 Compute the view digest over the snapshot's collections, excluding the cursor, and return it as a weak ETag with `Cache-Control: private, no-cache`; verify two reads of an unchanged view return the same tag
- [x] 8.2 Answer 304 with no body when `If-None-Match` matches the current digest; verify with tests for an unchanged view and for a visible change
- [x] 8.3 Implement cursor encoding and decoding (per Q1): legacy, user, version and `include`, encrypted with a key derived from the session secret; make `cryptography` a direct dependency in `pyproject.toml`; verify that a tampered cursor, another user's cursor and another legacy's cursor all decode as unusable, and that `uv lock` adds no new package
- [x] 8.4 Add the hidden-change tests from the `world-snapshot` spec: after another member saves a `personal` story with new claims, the caller's conditional request answers 304
- [x] 8.5 Gate: `just validate-backend` and `uv run pytest` pass

## 9. Incremental sync (PR 9)

- [x] 9.1 Implement the delta in `world_snapshot.py`: items named in the log after the cursor's version that the caller can see now, plus the list of all visible identifiers (design D4); verify with tests for a story added, a story deleted and nothing changed
- [x] 9.2 Add `since` to `GET /world`, answering with a full snapshot marked as full when the cursor is unusable, older than the log, issued with a different `include`, or older than a membership change addressed to the caller; verify one test per case
- [x] 9.3 Add an equivalence test: apply a randomized sequence of writes (story create, visibility change, delete, review marks, role change), sync after each for two members with different roles, and assert the client state equals a full snapshot every time
- [x] 9.4 Extend the hidden-change tests: after a hidden change, the caller's sync has no changed items and an unchanged list of visible identifiers
- [x] 9.5 Regenerate `contracts/world-v1.openapi.json`; verify the CI check passes
- [x] 9.6 Gate: `just validate-backend` and `uv run pytest` pass

## 10. Event stream: transport (PR 10)

- [x] 10.1 Add the `WORLD_EVENTS_ENABLED` setting (default true) and the stream settings (poll interval, heartbeat, lifetime, per-user and per-process limits); add the flag to `REQUIRED_CORE_API_ENV` in `infra/cdk/lib/config/runtime-env.ts` and set it to `"false"` in `infra/config/runtime-env/{prod,staging}.yaml`; verify `npx cdk synth` succeeds
- [x] 10.2 Implement the per-process watcher in `app/services/world_events.py` that polls `world_heads` for subscribed legacies only while a stream is open, using a short-lived session per poll; verify with a fake clock that it starts with the first subscriber and stops with the last
- [x] 10.3 Add `GET /events` in `app/routes/world_events.py` using the shared access dependency: accept `Last-Event-ID`, send heartbeat comments, end the stream at its lifetime with a reconnect hint, and release its slot when the client disconnects; verify with tests for heartbeat, lifetime and disconnect
- [x] 10.4 Enforce the per-user and per-process limits with 429, and answer 503 when the flag is off; verify with tests, including that existing streams continue when a new one is refused
- [x] 10.5 Add the `world.events.stream` span, `core_api_world_event_streams`, `core_api_world_stream_refusals_total{reason}` and the `world.events.opened` and `world.events.closed` log events; verify a test asserts the gauge returns to zero after a stream closes
- [x] 10.6 Gate: `just validate-backend` and `uv run pytest` pass

## 11. Event stream: what each subscriber is told (PR 11)

- [x] 11.1 On each wake-up, re-check the subscriber's membership, closing the stream if it is gone, and compute their view digest; send nothing when it is unchanged (per Q1); verify with the `world-events` scenario where another member saves a `personal` story
- [x] 11.2 When the digest changed, send a typed event for each change after the subscriber's cursor whose reference they can see, up to 20, and one `sync` when there are more or none (design D6); verify with tests for `claim.confirmed`, `story.created`, a story leaving the subscriber's view, and an `admirer` who receives nothing for new `proposed` claims
- [x] 11.3 On reconnect with `Last-Event-ID`, send an event if the view changed since that position and nothing otherwise; verify both cases
- [x] 11.4 Add tests for access changes: a removed member's stream closes and their reconnect is refused; a member whose role is lowered receives `sync`
- [x] 11.5 Add `core_api_world_events_sent_total{event}`; regenerate `contracts/world-v1.openapi.json`; verify the CI check passes
- [x] 11.6 Gate: `just validate-backend` and `uv run pytest` pass

## 12. App state: storage and API (PR 12)

- [x] 12.1 Add models `AppRegistration` and `AppState` (design D7) in `app/models/app_state.py` and the Alembic revision with the two partial unique indexes, the cascades, and the seeded `web` registration; verify the migration round-trips on the compose database
- [x] 12.2 Implement `app/services/app_state.py`: list, read, write with version precondition and create-only, remove, the size and count limits, and the role rule for shared writes (per Q4); verify with service tests including two writers at the same version
- [x] 12.3 Add the routes in `app/routes/world_app_state.py` with explicit operation names, on the shared access dependency; verify the scenarios in the `app-state` spec for scopes, unknown app, non-member, `admirer`, listing, stale write, create only, oversized and too many
- [x] 12.4 Add the `world.state.read` and `world.state.write` spans, `core_api_world_state_writes_total{scope,outcome}` and the `world.state.written` log event without the document's value; verify a test asserts the value is absent from the log record
- [x] 12.5 Gate: `just validate-backend` and `uv run pytest` pass

## 13. App state: ownership and events (PR 13)

- [x] 13.1 Add the `apps` section to the user data export in `app/services/settings.py`: the user's private documents in every legacy and the shared documents of legacies they created; verify an export test
- [x] 13.2 Add deletion tests: deleting a legacy leaves no app state for it; deleting an account removes that member's private documents and clears their identity on shared documents they last wrote
- [x] 13.3 Note a `state.updated` change on every write and removal, addressed to the owner for private documents, and deliver the event on the stream to those who can read the document; verify the two `app-state` event scenarios
- [x] 13.4 Add the separation tests: a state write leaves the snapshot's ETag unchanged, removing all app state leaves the `kg_*` row counts unchanged, and no foreign key links the app tables and the `kg_*` tables in either direction
- [x] 13.5 Regenerate `contracts/world-v1.openapi.json`; verify the CI check passes
- [x] 13.6 Gate: `just validate-backend` and `uv run pytest` pass

## 14. SDK: generated client (PR 14)

- [x] 14.1 Add the type generator and the fetch client (design D8) to `apps/web`, pinned, and update both `package-lock.json` and `pnpm-lock.yaml`; verify `npm ci` and `pnpm install --frozen-lockfile` both succeed and the bundle-size check still passes
- [x] 14.2 Create `apps/web/src/sdk/world/` (per Q5) with the generated types, an `sdk:generate` script that reads `contracts/world-v1.openapi.json`, and a typed client for every operation that sends the session cookie and supports `If-None-Match` and `If-Match`; verify client tests with MSW for a 200, a 304, a 412 and an error
- [x] 14.3 Add app-state helpers that carry the version from a read into the next write; verify a test for a stale write surfacing as a typed conflict
- [x] 14.4 Add the lint rules from the `world-contract` spec: no `/api/world` path outside `src/sdk/world/`, and no import from the rest of the app inside it; exempt `src/features/knowledge/api/knowledge.ts` until group 16 removes it; verify by adding a violating line and seeing `just validate-frontend` fail
- [x] 14.5 Extend the CI drift job to regenerate the client types and fail on a difference; verify by editing the document locally and seeing the check fail
- [x] 14.6 Gate: `just validate-frontend` and `npm run test` pass

## 15. SDK: snapshot store and subscription (PR 15)

- [x] 15.1 Implement the snapshot store: load a full snapshot, sync from a cursor, apply a delta by updating changed items and dropping anything missing from the visible identifiers, replace everything on a full response, and fetch a full snapshot when the visible identifiers name an item it does not hold; verify with unit tests for each path
- [x] 15.2 Implement the subscription on `EventSource`: call back on every event, close while the tab is hidden and reopen with a sync when it is visible again, and on an error make one sync call and stop for good on 401 or 403; verify with a fake `EventSource`
- [x] 15.3 Fall back to syncing when the tab regains focus when the stream answers 503 or 429; verify with a test
- [x] 15.4 Gate: `just validate-frontend` and `npm run test` pass

## 16. Web: People & Places on the snapshot (PR 16, per Q6)

- [x] 16.1 Add `useWorld(legacyId)` in `src/features/knowledge/hooks/`, holding the snapshot under `['world', legacyId]` and requesting disputed claims for reviewers; verify hook tests with MSW
- [x] 16.2 Add selectors that derive the grouped details, each detail's relationship notes and source stories, and the "Marked as not right" group from the snapshot; point `KnowledgeSection`, `DetailCard` and `describe.ts` at them and page "Show more" on the client; verify the existing component tests for grouping, labels, the empty state and the read-only view pass with their assertions unchanged
- [x] 16.3 Move the review mutation onto the SDK with optimistic patches to the snapshot, keeping undo, rollback and the retry message; verify the existing review tests pass with their assertions unchanged
- [x] 16.4 Delete `api/knowledge.ts`, `hooks/useKnowledge.ts`, `hooks/knowledgeCache.ts` and their tests, and remove the lint exemption from 14.4; verify the typecheck passes and nothing imports them
- [x] 16.5 Port `tests/e2e/legacy-details-review.spec.ts` to mock the snapshot and review routes; verify `npm run test:e2e` passes the same four flows
- [x] 16.6 Gate: `just validate-frontend` and `npm run test` pass

## 17. Web: live updates and the "New" label (PR 17)

- [x] 17.1 Subscribe to the legacy's events while the section is mounted and sync the snapshot on each event; hold back a synced value for a claim whose own mark is still being saved; verify the four scenarios of "The section stays current" in the `legacy-knowledge-review` spec
- [x] 17.2 Add the "New" label (per Q3): read the member's `details.last-seen` document for app `web`, label entities created after it for this visit, then write the current time; verify the four scenarios of "Newly gathered details are marked quietly"
- [x] 17.3 Extend the calm-presentation test: the section shows no count of new details and nothing on the tab; verify it passes
- [x] 17.4 Add a Playwright test: with the section open, a mocked stream event followed by a changed snapshot makes a new detail appear without a reload; verify `npm run test:e2e` passes
- [x] 17.5 Gate: `just validate-frontend` and `npm run test` pass

## 18. Rollout and verification in the running stack

- [x] 18.1 In the compose stack, open People & Places in one browser tab, save a story naming a new person in another, and record that the person appears without a reload and how long it took
- [x] 18.2 As a second member in another browser, confirm a detail and record that the first member's section shows it as confirmed with the second member's name
- [x] 18.3 As the second member, save a `personal` story naming a new place; record from the browser's network panel that the first member's stream delivered no event, and that their conditional snapshot request answered 304
- [x] 18.4 Close a tab with the section open and record from `core_api_world_event_streams` and the `world.events.closed` log line that its slot was released within one heartbeat
- [x] 18.5 Leave the section and return after saving another story; record that only the new detail shows "New". Request a data export and confirm the `apps` section contains the `details.last-seen` document
- [x] 18.6 Set `WORLD_EVENTS_ENABLED=false`, restart core-api, and record that the section still loads and refreshes on returning to the tab
- [x] 18.7 Update `CLAUDE.md` (knowledge layer section), `docs/architecture/MVP-SIMPLIFIED-ARCHITECTURE.md` and a World API page under `apps/docs/docs/developer-guide/` to describe the snapshot, sync, events, app state and how to regenerate the document and client; verify `just docs-build` succeeds
- [ ] 18.8 Staging: set `WORLD_EVENTS_ENABLED` to true, repeat 18.1 to 18.4, and record open stream count, database connections and RDS CPU while two browsers hold streams for ten minutes
- [ ] 18.9 Production, with the owner's go-ahead: set `WORLD_EVENTS_ENABLED` to true, repeat 18.1, and record what was observed
- [ ] 18.10 Archive the change with `/opsx:archive` after the last PR merges
