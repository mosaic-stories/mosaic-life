Each group below is sized to land as one PR (< 400 LOC) and carries its own tests. Groups are ordered by dependency. Groups 1 to 5 ship with no visible change. Groups 6 to 8 replace the story prompt cards. Groups 9 and 10 remove the prompt feature. Items follow the owner's decisions of 2026-12-05, the recommended option for every open question and design decision.

## 1. Question catalog (PR 1)

- [x] 1.1 Create `app/config/question_catalog.yaml`. It holds, for each house rule (`no_home`, `home_thin`, `object_untold`, `no_objects`), one to three phrasings with `{name}`/`{entity}` placeholders and one written reason. It also holds the starters: the 14 templates from `prompt_templates.yaml` with their ids kept (`meals_*` tagged `lens: house`, the rest no lens), plus at least six new house routine starters. Have the copy reviewed against the product's warm register before merge
- [x] 1.2 Add `app/services/questions/catalog.py`: a typed, cached loader that validates unique ids, known rule names, known lenses and only known placeholders, and fails at load on a malformed entry. Verify with tests for each validation failure and for the shipped file loading cleanly, then run `just validate-backend`

## 2. Rules, identifiers and order (PR 2)

- [x] 2.1 Add `app/services/questions/rules.py`: pure functions taking a `WorldView` and a map of `attrs` for the view's place and object nodes, returning candidate gap questions for the four house rules (design Rules table). Count only readable evidence stories from the view. Verify with one test per rule, firing and not firing
- [x] 2.2 Add `app/services/questions/ids.py` (question key per design D2) and `app/services/questions/rank.py` (D5 order: rule priority, newest entity, name, id; starters sorted by sha256(`user_id|date|starter_id`); lens filtering per D9; limit and `has_more`). Phrasing choice per entity must be deterministic. Verify with tests for stable keys across members, keys not containing node ids, gap-before-starter order, a different starter order on a different date, `lens=house` excluding lensless starters, and `has_more` without counts
- [x] 2.3 Add a visibility test built on `compute_world_view` against the test database: a residence evidenced only by another member's `personal` story yields `no_home` and no question naming it; an object whose identity claim is disputed yields no `object_untold`; a suggested residence with one readable story yields `home_thin` for a reviewer. Run `just validate-backend`

## 3. Responses storage (PR 3)

- [x] 3.1 Add the `QuestionResponse` model (design D7) in `app/models/question_response.py`, register it, and write the Alembic revision with the composite primary key, the check constraint and the foreign-key actions. Verify that `alembic upgrade head`, `downgrade -1` and `upgrade head` round-trip on the compose database
- [x] 3.2 Add `app/services/questions/responses.py`: upsert a response, and load the caller's active hidden keys for a legacy (`answered` always; `put_away` when `updated_at` is under 30 days old). Verify with tests for latest-wins, the 30-day lapse (using a fixed clock) and isolation between members
- [x] 3.3 Add the `questions` section to the data export (`routes/settings.py`) and test that account deletion, legacy deletion, and story or conversation deletion behave as the `world-questions` spec says. Run `just validate-backend`

## 4. Questions read (PR 4)

- [x] 4.1 Add `app/services/questions/read.py`. It computes the caller's view (default status scope), loads `attrs` for visible place and object nodes in one query, applies the rules, starters and responses, and ranks. Callers below `advocate` get an empty list without running the rules. Add the span, metric and log event from the design's Observability section. Verify with tests that the read writes no row, leaves the world head unchanged and never constructs an LLM provider
- [x] 4.2 Add `app/routes/world_questions.py` with `GET …/questions` (`listQuestions`). It validates `lens` (only `house`; otherwise 422) and `limit` (1–20), sets the ETag from view digest + responses + date, answers 304 on a match, and sends `Cache-Control: private, no-cache`. Add the response schemas to `app/schemas/world.py`. Verify with route tests for advocate, admirer, non-member, unknown lens, 304 and a new tag after a response
- [x] 4.3 Run `just world-openapi` and `just world-sdk`, commit the regenerated contract and types, and add `listQuestions` to the SDK module in `apps/web/src/sdk/world/`. Verify that the `world-contract` check passes locally, then run `just validate-backend` and `just validate-frontend`

## 5. Answer writes (PR 5)

- [x] 5.1 Add `PUT …/questions/{question_id}/response` (`respondToQuestion`). It requires `advocate`, returns 404 unless the key is among the caller's open questions, and returns 422 unless the story is the caller's own and belongs to the legacy. Add the `world.questions.respond` span and the responses counter. Verify with route tests for each refusal and for a successful answer and put-away
- [x] 5.2 Add `POST …/questions/{question_id}/conversation` (`startQuestionConversation`). It runs the same open-question check, creates the biographer conversation linked to the legacy with the question text as the first user message, records `answered` with the conversation, and returns `{conversation_id}`, all in one transaction. Accept seed mode `question` in `routes/ai.py` with the same behavior as `story_prompt`, and keep `story_prompt` accepted. Verify with tests that a closed question creates no conversation, and that seeding with `question` streams an opening under the `chat_message` limits
- [x] 5.3 Regenerate the contract and types, add both calls to the SDK module, and verify as in 4.3

## 6. Web: questions feature (PR 6)

- [x] 6.1 Create `apps/web/src/features/questions/` with TanStack Query hooks over the SDK: `useQuestions(legacyId, {limit})`, `useRespondToQuestion`, and `useStartQuestionConversation`. The two mutations update the cached list optimistically, and every hook refetches on window focus. Verify with hook tests using the SDK test helpers
- [x] 6.2 Add a `QuestionCard` component that shows the legacy name, the question and a "Why this question?" disclosure for gap questions only, with "Write about it", "Talk it through", "Another question" (cycles through the loaded list, then fetches a larger limit, with no write) and "Not now". It shows no counts or progress. Verify with component tests for each control, the no-reason starter case and the empty state (renders nothing), then run `just validate-frontend`

## 7. Web: legacy page and writing (PR 7)

- [x] 7.1 Replace `StoryPromptWidget` in `LegacySidebar.tsx` with `QuestionCard` for that legacy, shown only to `advocate` and above. When the page already holds the legacy's World subscription (People & Places), invalidate questions on its events, without opening a stream of its own. Verify with component tests for advocate, admirer and the no-extra-stream rule
- [x] 7.2 "Write about it" navigates to `/legacy/:id/story/new` with `seedQuote` and `questionId` in state. `StoryEditPage` records `respondToQuestion(answered, story_id)` once, right after the draft is created on first input, and never on navigation or when the member leaves without typing. Verify with edit-page tests for both paths, and a Playwright scenario showing no write before first input
- [x] 7.3 "Talk it through" calls `startQuestionConversation` and navigates to `/legacy/:id?tab=ai&conversation=…&seed=question`. Update `AISection`/`seedPrompt.ts` to pass the `question` seed mode. Verify with a component test, then run `just validate-frontend`

## 8. Web: Overview (PR 8)

- [x] 8.1 Replace `StoryPromptCard` on `DashboardPage` with the question card for the chosen legacy (design D6). Choose the legacy where the member most recently wrote among `advocate`+ legacies from the list Overview already loads, falling back to `updated_at`. Make no request when no such legacy exists, and never delay the greeting, waiting card, legacies or recent stories. Verify with page tests for legacy choice, the admirer-only case and independent loading, update the affected Playwright scenarios, then run `just validate-frontend`

## 9. Remove story prompts (PR 9)

- [x] 9.1 Remove `routes/prompts.py` and its mount, `services/story_prompts.py`, `schemas/story_prompt.py`, `config/prompt_templates.py`, `config/prompt_templates.yaml`, the `story_prompt` seed-mode name, and their tests. Keep the `StoryPrompt` model until group 10. Remove `apps/web/src/features/story-prompts/` and any remaining imports. Verify that `grep -r "api/prompts\|story-prompts\|story_prompt" services apps/web/src` finds nothing outside the model and migrations, then run `just validate-backend` and `just validate-frontend`

## 10. Drop the prompts table (PR 10)

- [x] 10.1 Remove `models/story_prompt.py` and its registration, and write an Alembic revision that drops `story_prompts`, whose downgrade recreates the empty table with its partial unique index. Verify that `upgrade head`, `downgrade -1` and `upgrade head` round-trip on the compose database, then run `just validate-backend`

## 11. Docs, rollout and verification

- [x] 11.1 Add a questions section to `apps/docs/docs/developer-guide/world-api.md` (read, lenses, rules, identifiers, responses, conversation handoff, regeneration). Update the World API paragraph in `CLAUDE.md` if the rules there change. Verify that `just docs-build` succeeds
- [x] 11.2 Before group 6 merges, run a read-only query on staging and record the share of place nodes with `place_type = residence` and the share of object nodes with a `description`. If residences are rare, raise the `no_home` widening in the design's Risks section with the owner before the cards ship
  - Result (owner, 2026-12-05): no place nodes with `place_type = residence` exist yet, so `no_home` fires for every legacy until extraction sets it. The widening (places evidenced with `set_at` by at least two stories) is still open for the owner.
- [x] 11.3 In the compose stack, as an `advocate` on a legacy with no home described: open Overview and record the question shown and its legacy. Choose "Write about it", type a sentence about the home, and record that the draft was created and that the question no longer appears on Overview or the legacy sidebar
- [x] 11.4 As the same member, choose "Talk it through" on another question and record that the AI chat opened on a biographer conversation starting with the question and that the opening streamed. Choose "Not now" on a third question, open the legacy in a second browser context as the same member, and record that it is hidden there
- [x] 11.5 As a second member, save a `personal` story naming a residence and let gathering finish. Record that the first member still receives `no_home` and that no question names that residence. As an `admirer`, record that neither card is shown and no questions request is made
- [x] 11.6 Request a data export and record that its `questions` section lists the responses from 11.3 and 11.4. Confirm that `/api/prompts/current` answers 404 and that Overview makes no request to it
- [x] 11.7 Staging: repeat 11.3 and 11.4, and record `core_api_world_questions_duration_seconds` and the RDS CPU while doing so
  - Result (owner, 2026-12-05): staging validated and accepted; the duration metric and RDS CPU were not recorded.
- [x] 11.8 Archive the change with `/opsx:archive` after the last PR merges
