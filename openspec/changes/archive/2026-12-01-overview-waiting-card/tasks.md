Written to the owner's decisions of 2026-11-29 (proposal.md, Open Questions 1 to 8). Line counts are estimates of hand-written lines per PR; each PR stays under 400. Paths are relative to `services/core-api` in groups 2 and 3 and to `apps/web` in groups 4 to 7 unless they start at the repository root.

## 1. Approval

- [x] 1.1 Record the owner's answers to proposal Open Questions 1 to 8 as `→ Decision:` lines in proposal.md, with the final wording for question 4. If an answer differs from the recommendation, update the spec deltas, design.md and the groups below to match. Verify with `npx -y @fission-ai/openspec@latest validate overview-waiting-card --strict`. *Done 2026-11-29: questions 1 to 7 taken as recommended and the draft wording approved. Question 8 was answered differently: People & Places shows confirmed details first, then the details needing feedback; the card's link lands at the top, where one line links down to them; the parts are headed "Confirmed" and "Suggested from stories". The `legacy-knowledge-review` and `overview-waiting` deltas, design D5 to D7 and groups 4, 6, 7 and 8 were updated to match; strict validation passes.*

## 2. The waiting read: service (one PR; about 300 lines)

- [x] 2.1 Add the response models for the read (viewer, and `details` with `count`, `newest_at` and `sample` of `id`, `type`, `name`) to `app/schemas/world.py`, per design D3. Verify with `just typecheck-backend`.
- [x] 2.2 Add `app/services/world_waiting.py` with one function that takes a `KnowledgeAccess` and returns the read, built from the existing helpers in `knowledge_read.py` (design D2). A caller who cannot review gets zero and an empty sample without any claim query. Emit the span `world.waiting.read`, the histogram `core_api_world_waiting_duration_seconds` and the log event `world.waiting.served` (no names in logs). Add `tests/test_world_waiting.py` covering: a reviewer's count, the three newest names in order and `newest_at`; everything reviewed; a legacy with no stories; an admirer. Verify with `uv run pytest tests/test_world_waiting.py`.
- [x] 2.3 Add the visibility and parity tests to the same file: for another member's personal story, another author's draft, mixed evidence, a disputed identity, a confirmed identity and the legacy's subject, assert that the read's count and names equal the non-subject entities with a `proposed` identity claim in `compute_world_view` for the same caller. Add one test that a hidden change leaves the read identical. Verify with `uv run pytest tests/test_world_waiting.py`, on SQLite and again with `TEST_DATABASE_URL` set to the compose PostgreSQL.
- [x] 2.4 Verify the PR as a whole with `just validate-backend` and `uv run pytest`.

## 3. The waiting read: route and contract (one PR; about 250 lines plus the regenerated contract and types)

- [x] 3.1 Add `app/routes/world_waiting.py`: `GET /api/world/v1/legacies/{legacy_id}/waiting` on `world_access`, with `operation_id="getWaiting"`, the experimental marking, and `Cache-Control: private, no-cache`. Register the router in `app/main.py`. Add `tests/test_world_waiting_api.py` covering 401, 403 for a non-member and for a missing legacy (same answer), an admirer, a reviewer, and the cache header. Verify with `uv run pytest tests/test_world_waiting_api.py`.
- [x] 3.2 Add a read-only test to the same file: after the request, the legacy's change-log head and row count are unchanged, a sync from a cursor held before it reports no changed items, and (using the helpers in `tests/test_world_event_delivery.py`) a subscriber is sent nothing. Verify with `uv run pytest tests/test_world_waiting_api.py`.
- [x] 3.3 Run `just world-openapi` and `just world-sdk` and commit `contracts/world-v1.openapi.json` and `apps/web/src/sdk/world/schema.d.ts`. Add `getWaiting` to the expected operations in `tests/test_world_contract.py`. Verify with `uv run pytest tests/test_world_contract.py`, and by running both recipes again and confirming `git status` shows no change.
- [x] 3.4 Add the operation to the table in `apps/docs/docs/developer-guide/world-api.md` and a short section: what "waiting" means, the fields, that the read is read-only and notes no change, and that it agrees with the snapshot. Verify with `just docs-build`.
- [x] 3.5 Verify the PR as a whole with `just validate-all`, `uv run pytest` and `npm run test` in `apps/web`.

## 4. People & Places: confirmed first, then suggested (one PR; about 350 lines)

- [x] 4.1 Add a pure selector to `src/features/knowledge/selectors.ts` that splits the main list into its confirmed part and its suggested part, each keeping the order by name, with cases in `selectors.test.ts`. Verify with `npm run test -- selectors`.
- [x] 4.2 Draw the two parts in `KnowledgeSection` per design D7: "Confirmed", then "Suggested from stories", each grouped by kind and paging 50 at a time on its own; a part with nothing in it is not drawn; "Marked as not right" stays last. Add `KnowledgeSection.parts.test.tsx` covering each scenario of the requirement "Confirmed details come before details no one has reviewed", including 60 confirmed and two suggested details (both suggested are on the page without "Show more") and that marking a suggested detail as right moves it to the first part with Undo still offered. Verify with that Vitest file.
- [x] 4.3 Add the line at the top of the section, "Some details further down haven't been looked at yet." with the link "Go to them", which moves the page and keyboard focus to the second part's heading. Show it only when both parts are present and the member can review; state no number. Add cases to `KnowledgeSection.parts.test.tsx` for each scenario of the requirement "Reviewers can reach the unreviewed details in one step". Verify with that Vitest file.
- [x] 4.4 Update the existing tests that assume one mixed list (`KnowledgeSection.test.tsx`, `KnowledgeSection.live.test.tsx`, `KnowledgeSection.new.test.tsx`, `ReviewActions.test.tsx`) and the Playwright specs `tests/e2e/legacy-details-review.spec.ts` and `legacy-details-live.spec.ts`, changing only what the new order requires. Add one Playwright case: confirmed details come before suggested ones, and the line's link moves to the second part. Verify with `npm run test -- knowledge` and `npm run test:e2e -- legacy-details`.
- [x] 4.5 Verify the PR as a whole with `just validate-frontend`, `npm run test` and `npm run test:e2e`.

## 5. Overview: asking each legacy (one PR; about 350 lines)

- [x] 5.1 Add `src/sdk/world/waiting.ts` with one function that calls `getWaiting` through the generated client, export it and its types from `src/sdk/world/index.ts`, and add `waiting.test.ts` for the request path and the error mapping. Verify with `npm run test -- sdk/world/waiting`.
- [x] 5.2 Add `src/features/knowledge/hooks/useWaiting.ts` per design D4 and D5: takes the legacy list Overview already loads, skips entries marked `admirer`, asks for at most 24 (newest created first), one query per legacy with a 60 second stale time, and returns the legacies that have something waiting for a member who can review, newest waiting detail first, each with its items tagged by kind (design D8). A failed request leaves that legacy out. Add `useWaiting.test.ts` covering order, the cap, the skipped hint, `can_review: false`, a failure, and nothing waiting. Verify with that Vitest file.
- [x] 5.3 In `src/features/knowledge/hooks/useKnowledgeReview.ts`, mark that legacy's waiting answer stale when a review action settles. Add a case to `components/ReviewActions.test.tsx` asserting it. Verify with `npm run test -- ReviewActions`.
- [x] 5.4 Verify the PR as a whole with `just validate-frontend` and `npm run test`.

## 6. Overview: the card (one PR; about 380 lines)

- [x] 6.1 Add `legacyDetailsPath(legacyId)` (`/legacy/{id}?tab=details`) to `src/lib/navigation.ts` next to `legacyMediaPath`, with a unit test. Verify with `npm run test -- navigation`.
- [x] 6.2 Add `src/features/knowledge/components/WaitingCard.tsx` per design D6, without "Not now": nothing rendered while loading, on failure or when nothing is waiting; the heading "Gathered from stories" and its line; per legacy its picture, name, up to three detail names and "and others" when there are more; the link "Take a look" from `legacyDetailsPath`; three legacies at first with "Show more"; a labelled section whose links name their legacy. Add `WaitingCard.test.tsx` covering each of those, that no number is shown, and that the rendered text contains none of `claim`, `dispute` or `entity`. Verify with that Vitest file.
- [x] 6.3 Place the card in `src/pages/DashboardPage.tsx` directly below `StoryPromptCard`. Extend `DashboardPage.test.tsx`: the card appears there when something is waiting, and the page renders as before when nothing is. Verify with `npm run test -- DashboardPage`.
- [x] 6.4 Verify the PR as a whole with `just validate-frontend` and `npm run test`.

## 7. Overview: "Not now" and the browser test (one PR; about 320 lines)

- [x] 7.1 Add `src/features/knowledge/hooks/putAway.ts`: remembers, on the device, per signed-in user and legacy, the `newest_at` and `count` seen when the member chose "Not now", and answers whether an entry is still put away (hidden until the read reports something newer or more). Add `putAway.test.ts` covering put away, newer details, more details, another user on the same device, and storage that is unavailable. Verify with that Vitest file.
- [x] 7.2 Add the "Not now" control to each entry of `WaitingCard`, labelled with its legacy, and hide the card when every entry is put away. Extend `WaitingCard.test.tsx` with the four scenarios of the `overview-waiting` requirement "A member can put an entry away". Verify with that Vitest file.
- [x] 7.3 Add `tests/e2e/overview-waiting.spec.ts`, mocking `/api/me`, the legacy list, the waiting read and the snapshot as the existing specs do: the card lists a legacy with its detail names and no number; "Take a look" opens that legacy's People & Places at the top, and the line there leads to the same names under "Suggested from stories"; with nothing waiting there is no card and no text saying the member is finished; no navigation item carries a badge; at 375 pixels wide the page does not scroll horizontally. Verify with `npm run test:e2e -- overview-waiting`.
- [x] 7.4 Verify the PR as a whole with `just validate-frontend`, `npm run test` and `npm run test:e2e`.

## 8. End-to-end verification

- [x] 8.1 Drive the running compose stack (`docker compose -f infra/compose/docker-compose.yml up -d`, with `KNOWLEDGE_EXTRACTION_ENABLED` on) as a signed-in member and record here what was observed. As an advocate of a legacy with confirmed and suggested details: Overview shows the card below the story prompt, naming that legacy and details that appear under "Suggested from stories" on its People & Places section; no number, badge or "caught up" text appears anywhere. Follow "Take a look": the section opens at the top with "Confirmed" first; the line at the top leads to "Suggested from stories", which holds the names the card showed. Mark each of them as right (each moves to "Confirmed"), return to Overview without reloading, and the legacy is gone from the card. Save a story that names a new person, wait for gathering, return to the tab: the legacy is listed again. Choose "Not now": the entry stays away after a reload and returns after another new detail is gathered. As an admirer of a legacy with suggested details: no entry for it, and its People & Places shows one part and no line. As a member whose only suggested detail comes from another member's personal story: no entry. With six legacies open to review and People & Places open in a second tab: that section still updates live. In the core-api logs, confirm one `world.waiting.served` line per legacy asked and none carrying a detail's name; in the browser's network panel, confirm Overview makes no snapshot request and opens no event stream.

## Validation evidence: task 8.1, 2026-12-01

Not driven locally. The compose stack ran `develop` at `a945cc3` (groups 2 to 7, PRs #187 to #192) with gathering on, and local data was prepared for every case below, but no browser available here could sign in: the local stack signs in only at `https://mosaic.m5.build-it.xyz`, the desktop app's browser pane blocks that address's scripts (`net::ERR_BLOCKED_BY_CLIENT`), and Claude in Chrome was not connected. The prepared data was removed again.

Checked by the owner on staging after `develop` deployed. The owner reported the check as done ("All set"); no further detail was given, so the list below is the checklist that was confirmed, not separately observed output.

- Card: Overview shows "Gathered from stories" below the story prompt, naming the legacy and the details that sit under "Suggested from stories"; no number, badge or "caught up" text anywhere.
- Take a look: People & Places opens at the top with "Confirmed" first; the line leads to "Suggested from stories", which holds the names the card showed.
- After review: each detail marked as right moves to "Confirmed", and back on Overview, without reloading, the legacy is gone from the card. A new story naming a new person lists it again once gathered.
- Not now: the entry stays away after a reload and returns when another new detail is gathered.
- Admirer: no entry for the legacy; its People & Places shows one part and no line.
- Another member's personal story as the only source of a suggested detail: no entry.
- Six legacies open to review, with People & Places open in a second tab: that section still updates live.
- Server and network: one `world.waiting.served` line per legacy asked, none carrying a detail's name; Overview makes no snapshot request and opens no event stream.

## Workflow follow-up

- Archive the change with `/opsx:archive` after the last PR merges. This creates the `overview-waiting` and `world-waiting` living specs and adds two requirements to `legacy-knowledge-review`.
- When the question engine is proposed, add its requirements to `overview-waiting` and `world-waiting` (design D8) instead of creating a second card.
