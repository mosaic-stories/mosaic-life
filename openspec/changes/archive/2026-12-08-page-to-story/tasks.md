Each group below lands as one PR of under 400 LOC and carries its own tests. Groups are ordered by dependency. Routing tags follow [Task routing](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md#task-routing). Items assume the recommended option for every open question. If the owner chooses otherwise, update the affected tasks before applying.

**Cross-change dependency.** Groups 1 to 6 can start before `story-attachments` merges. Groups 7 and later need its `story_attachments`, `can_read_media`, World upload operations and source rendering on the read page.

**Framework boundary.** Groups 2 to 5 are the whole jobs framework. `recording-to-story` and `photo-intake` only register kinds, periodic jobs and provider checks against it. A need they find that it does not meet comes back to this change, or to a follow-up of it, and is not patched in theirs.

## 1. ADR 0004 (PR 1)
Depends on: approval of this change. Parallel with: 2, 6.

- [x] 1.1 [sonnet] Write `docs/adr/0004-capture-before-memory-house.md` (design D11). It records the new order after the question engine and the jobs worker running inside core-api, with the separate-service alternative. Add a dated note to ADR 0003's "Follow-on Changes" pointing to it. Check that every relative link resolves (`grep -o '](\.[^)]*)'` and open each path)
- [x] 1.2 [owner] Review and accept ADR 0004

## 2. Jobs table, registry and enqueue (PR 2)
Depends on: approval of this change. Parallel with: 1, 6.

- [x] 2.1 [opus] Add the `Job` model (`app/models/job.py`, design D1), including `priority`, `reschedules`, a nullable `user_id` and `wait_reason`, and register it. Write the Alembic revision with the check constraints, the three partial indexes and the partial unique index on `dedupe_key`. Verify that `uv run alembic upgrade head`, `downgrade -1` and `upgrade head` round-trip on the compose database
- [x] 2.2 [opus] Add `app/jobs/registry.py` and `app/jobs/enqueue.py`:
  - `job_kind(name, *, payload_model, priority=100, max_concurrent=None, max_attempts=5, max_reschedules=100, lease_seconds=90, timeout_seconds=600, needs_provider=None, on_waiting=None, on_failed=None)`
  - `periodic_job(name, *, every, payload_model=None, priority=200, lease_seconds=90, timeout_seconds=600)`, which implies `max_concurrent=1` and no user
  - `register_provider_check(name, check)`
  - `enqueue(db, kind, payload, *, user_id, legacy_id=None, dedupe_key=None, run_after=None, priority=None)`, which adds to the caller's session, validates the payload and returns the existing job for a duplicate `dedupe_key`

  Registration fails at import on a duplicate name or a `needs_provider` with no registered check. Verify with tests for those failures, the priority default and its override, a rolled-back enqueue leaving no row, and dedupe returning the first job. Run `just validate-backend`

## 3. Claim and outcomes (PR 3)
Depends on: 2. Parallel with: 1, 6.

- [x] 3.1 [opus] Add `app/jobs/claim.py`: `claim_next(worker_id)` in its own committed transaction. It takes the jobs-claim advisory lock, finds the kinds at their `max_concurrent`, and runs the claim ordered by `priority, run_after, created_at` with `FOR UPDATE SKIP LOCKED` (design D1). Verify against the test PostgreSQL that:
  - two concurrent claims never return the same job
  - a lower `priority` value is claimed first, then the earlier `run_after`, then the earlier `created_at`
  - with `max_concurrent=2` and two of a kind running, a third is skipped while another kind is claimed
  - fifty priority-60 jobs and one priority-10 job queued later → the priority-10 job is claimed next
- [x] 3.2 [opus] Add `app/jobs/outcomes.py` and `JobContext`:
  - `heartbeat()`, which fails if the lease was taken
  - `succeed`
  - `retry`, with backoff 30 s × 2^(n−1), capped at 30 min, ±20% jitter
  - `fail`, which runs `on_failed` in the same transaction
  - `wait(reason)`, which returns the attempt and runs `on_waiting` in the same transaction, and is refused for kinds without `needs_provider`
  - `reschedule(after_seconds)` via `RescheduleJob`, which clears the lease, sets `run_after`, returns the attempt and increments `reschedules`. Past `max_reschedules` the job fails with `reschedule_limit`
  - `RetryableJobError`, `PermanentJobError` and `RescheduleJob`

  Verify with tests for:
  - each transition
  - the backoff schedule under a fixed clock and seeded jitter
  - neither `reschedule` nor `wait` consuming an attempt
  - the reschedule limit
  - hooks running in the status change's transaction (a hook error rolls the change back)

  Run `just validate-backend`

## 4. Worker loop and lifespan (PR 4)
Depends on: 3. Parallel with: 1, 6.

- [x] 4.1 [opus] Add `app/jobs/worker.py` (design D2). `JobWorker` runs `JOBS_WORKER_CONCURRENCY` claim loops with a 2 s idle sleep. For each claimed job it:
  - calls the kind's provider check first, if it declares one, and on failure makes the job wait without calling the handler
  - runs the handler under `timeout_seconds`, with an automatic 30 s heartbeat task
  - cancels the handler when a heartbeat finds its lease taken
  - maps exceptions to outcomes (`AIProviderError.retryable` → retry)

  `stop()` stops claiming, waits `JOBS_SHUTDOWN_GRACE_SECONDS`, then cancels and releases leases without using attempts. Verify with tests for:
  - success
  - a retryable failure, then success
  - a permanent failure
  - a timeout
  - a provider check failing → waiting, with the handler never called
  - a kind without `needs_provider` running when every provider check fails
  - lease loss cancelling the handler
  - release on `stop()`
- [x] 4.2 [sonnet] Start and stop the worker in the `main.py` lifespan behind `JOBS_WORKER_ENABLED` (default true; false in the test settings), and add `JOBS_WORKER_CONCURRENCY` and `JOBS_SHUTDOWN_GRACE_SECONDS` to `config/settings.py`. Add the job spans, metrics and log events from the design's Observability section. Verify with a lifespan test that the worker starts and stops, and that nothing starts when disabled. Run `just validate-backend`
- [x] 4.3 [haiku] Set `JOBS_WORKER_ENABLED: "false"` in `infra/config/runtime-env/staging.yaml` and `prod.yaml`, and `true` in compose `infra/compose/.env` (or the core-api environment block). Verify that `cd infra/cdk && npx cdk synth --quiet` succeeds and the env var appears in the core-api task definition

## 5. Sweeper and periodic jobs (PR 5)
Depends on: 4. Parallel with: 1, 6.

- [x] 5.1 [opus] Add `app/jobs/sweeper.py`, run by the worker every 60 s. Each cycle:
  - re-queues `running` jobs whose `locked_at` is older than their kind's lease
  - re-queues `waiting` jobs whose provider check now passes
  - enqueues each periodic job for the current window with `dedupe_key = periodic:{name}:{window_start}`
  - deletes `succeeded` jobs after 30 days and `failed`/`cancelled` jobs after 90 days
  - sets the `jobs_queued` gauge

  Add `app/jobs/__main__.py` to run the worker on its own. Verify with tests for:
  - a simulated kill: no heartbeat, then reclaimed by a second worker
  - a waiting job resuming when its check flips
  - two sweepers in the same window enqueueing a periodic job once
  - a periodic job still running from the last window not starting a second run
  - retention by age and status

  Run `just validate-backend`

## 6. Model call with images, storage reads, image preparation (PR 6)
Depends on: approval of this change. Parallel with: 1 to 5.

- [x] 6.1 [sonnet] Add Pillow to `services/core-api/pyproject.toml` with `uv add pillow`. Confirm that `docker compose -f infra/compose/docker-compose.yml build core-api` succeeds on the Python 3.15 slim image (wheel or builder-stage build). Record which one in the PR
- [x] 6.2 [sonnet] In `adapters/ai.py`:
  - add `TextPart`, `ImagePart`, `GenerateMessage`, `Usage` and `GenerateResult`
  - add `generate(messages, system_prompt, model_id, max_tokens=1024) -> GenerateResult` and `supports_images: bool` to `LLMProvider`

  Implement them in `BedrockAdapter` (non-streaming `converse`, image content blocks, resolved alias, usage in and out, `ai.generate` span, retryable mapping as in streaming). Verify with stubbed-client tests for text only, text plus two images, usage mapping and throttling → retryable
- [x] 6.3 [sonnet] Implement `generate` in `adapters/litellm.py` and `adapters/openai.py` (`image_url` data URLs, `usage` from the response) with the same tests. Then add `read_bytes(path, max_bytes)` to `StorageAdapter`, with local and S3 implementations that refuse objects over `max_bytes`, plus tests. Run `just validate-backend`
- [x] 6.4 [sonnet] Add `app/services/capture/images.py` with `prepare_page_image(data) -> (bytes, "image/jpeg")` (design D4: EXIF orientation, RGB, long edge ≤ `PAGE_READING_MAX_EDGE_PX`, quality 85 stepping to 70 above 3.75 MB, a decompression bomb raises `PermanentJobError`). Verify with fixture images: rotated, large, PNG with alpha, oversized pixel count. Run `just validate-backend`

## 7. Capture, derived text and usage tables (PR 7)
Depends on: 2; `story-attachments` merged. Parallel with: 3 to 6.

- [x] 7.1 [sonnet] Add the `DerivedText` (with `requested_by_user_id`), `Capture` (with `teller_choice`, `question_id` and `question_text`), `CaptureMedia` and `AIUsageEvent` models (design D5, D7, D8), register them, and write one Alembic revision. The capture `kind` check allows `page` only. Verify the upgrade/downgrade round-trip on the compose database
- [x] 7.2 [sonnet] Add `app/services/ai_usage.py` with `UsageRecord` and `record_usage(...)` (design D8). Verify with a test that the row is added to the caller's session and disappears when the caller rolls back
- [x] 7.3 [opus] Extend the data export (`services/settings.py`) with:
  - `captures`: kind, status, pages in order, `story_id`, `question_id`, `drafted_by_hand`
  - `derived_texts` for media the member owns
  - `ai_usage`

  Add tests for each deletion rule in the `story-capture`, `derived-text` and `ai-usage-ledger` specs:
  - account deletion removes captures, jobs and usage, and clears `requested_by_user_id` on others' derived text
  - legacy deletion removes captures and jobs, and keeps usage with a null legacy
  - media deletion removes its derived text
  - story deletion leaves the capture with a null `story_id`

  Run `just validate-backend`

## 8. Reading and the draft step (PR 8)
Depends on: 5, 6, 7.

- [x] 8.1 [sonnet] Add `app/services/capture/tidy.py` with `tidy_transcription(pages: list[str]) -> str` (design D3) and the strategy types (`TidyResult(text, usage: list[UsageRecord])`, the `TidyStrategy` protocol, `page_tidy` and `empty_tidy`). Verify with unit tests for:
  - wrapped lines joined
  - hyphenated line ends rejoined, with real hyphens kept
  - blank-line paragraphs kept
  - `[unclear]` kept
  - pages joined by a blank line
  - each markdown control (`#`, `>`, `-`, `*`, links, `![`, `<`, backticks) rendered as plain text
  - no word changed (property test: the multiset of words is unchanged apart from rejoined hyphenations)
- [x] 8.2 [opus] Add `app/services/capture/draft.py` `make_draft(db, capture, *, tidy, question_id=None) -> Story` and `app/services/capture/hooks.py` (`capture_on_waiting`, `capture_on_failed`), as in design D7:
  - it returns the existing draft if there is one
  - it commits before calling the strategy
  - in one transaction it re-checks contributor access, creates the story (with the question quote when given), attaches the sources in order, applies the teller (D9, a no-op until `story-told-by` ships), writes the strategy's usage, records the question answered when still open, and sets `ready`
  - after commit it indexes

  Verify with tests for:
  - a second call returning the same draft
  - the question quote and `answered` response
  - a closed question keeping the quote but writing no response
  - a demoted member → `failed`
  - strategy usage rows written with the draft and absent if the draft rolls back

  Run `just validate-backend`
- [x] 8.3 [opus] Add the `page.read` kind in `app/services/capture/page_read.py` (design D4) with `priority=10`, `max_concurrent=2`, `needs_provider="llm_images"` and the capture hooks. Register the `llm_images` provider check (`PAGE_READING_ENABLED` and `supports_images`). The handler:
  - sets `working`
  - for each page in order, skips it if a `transcription` exists, and otherwise reads, prepares and calls `generate`, then writes the derived text (`requested_by_user_id` = the capture's member) and `record_usage` in one transaction, and heartbeats
  - calls `make_draft(…, tidy=page_tidy, question_id=capture.question_id)`

  Verify with tests using a fake provider:
  - three pages become one draft with the tidied body and sources in order
  - a simulated kill after page 2 then a retry gives one transcription per page, three usage rows and one draft
  - reading off → `waiting` with no provider call, and on → resumes via the sweeper
  - a non-retryable error → `failed`

  Run `just validate-backend`
- [x] 8.4 [opus] Add the visibility guarantees as tests:
  - another member's snapshot ETag is unchanged across a capture's whole life (304)
  - the captured draft and its pages are absent from another member's story list and snapshot until published
  - `ingestion.py`, retrieval, graph context and AI context modules never query `derived_texts` (a test that scans their compiled SQL and imports)

  Run `just validate-backend`

## 9. Capture operations (PR 9)
Depends on: 8.

- [x] 9.1 [sonnet] Add `app/routes/world_captures.py` with `createCapture`, `getCapture`, `listCaptures`, `draftCapture` and `retryCapture` (design Contract), the response schemas in `app/schemas/world.py`, and the `capture` bucket in `config/ai_rate_limits.py` (20 per hour, 60 per day), enforced before any write on create and retry.
  - `createCapture` validates `question_id` against the caller's open questions and stores its text. It accepts `teller` and ignores it until `story-told-by` ships. It enqueues `page.read` in the same transaction as the capture.
  - Add the `capture.*` spans and metrics.

  Verify with route tests for:
  - an advocate creating, polling and listing open captures
  - an admirer → 403
  - another member's capture → 404
  - private confirmed upload with the correct origin and no gallery row → accepted. Eleven pages, someone else's media, an unconfirmed upload, a non-image, an already shared page, media with missing or different origin, an unknown question → 422 with nothing written
  - rate limit → 429 with `Retry-After` and nothing written
  - `draftCapture` from `waiting` and from `failed` (draft with pages, job cancelled) and from `working` → 409
  - `retryCapture` from `failed` (new job, fresh attempts, pages already read skipped) and from `working` → 409
- [x] 9.2 [opus] Add `listDerivedTexts` (`GET …/media/{media_id}/derived-texts`) under `can_read_media`. Verify that the uploader, a reader of a published story with the page as its source, a member when the page is attached only to another's draft (404) and a non-existent media id (same 404) behave as the `derived-text` spec says. Run `just validate-backend`
- [x] 9.3 [haiku] Run `just world-openapi` and `just world-sdk`, commit the contract and types, and export the six calls from `apps/web/src/sdk/world/`. Verify that the `world-contract` check passes locally, then run `just validate-backend` and `just validate-frontend`
- [x] 9.4 [haiku] Add `PAGE_READING_ENABLED`, `PAGE_READING_MODEL_ID` and `PAGE_READING_MAX_EDGE_PX` to `config/settings.py` defaults, compose and both runtime-env files, and set `JOBS_WORKER_ENABLED: "true"` for staging only. Verify that `npx cdk synth --quiet` succeeds

- [x] 9.5 [opus] Retain capture provenance for stories and sources and enforce A’s sharing policy for automated and manual drafts. Verify direct public writes fail after detachment, privacy survives version restore, and a job finishing after withdrawal cannot recreate the source, text or story.

## 10. Web: capture flow (PR 10)
Depends on: 9. Parallel with: 11, 13.

- [x] 10.1 [sonnet] Create `apps/web/src/features/capture/` with hooks over the SDK: `useCreateCapture`, `useCapture(legacyId, id)` (3 s `refetchInterval` while visible and not `ready`), `useOpenCaptures(legacyId)`, `useDraftCapture` and `useRetryCapture`, with a `captureKeys` factory. Verify with hook tests using the SDK test helpers
- [x] 10.2 [sonnet] Add the capture page at `/legacy/:legacyId/capture/page` (design D10):
  - a picker with `multiple`, plus a separate "Take a photo" input with `capture="environment"`
  - thumbnails with up and down reorder
  - uploads privately one by one through A's SDK upload calls, with an "n of m uploaded" line
  - "Read these pages" calls `createCapture` and goes to the progress page

  Nothing is uploaded before "Read these pages". Verify with component tests for ordering, the upload sequence and no request before the button
- [x] 10.3 [sonnet] Add the progress page at `/legacy/:legacyId/capture/:captureId`, with copy per state, "Write it myself" on `waiting` and `failed`, and "Try again" on `failed`, replacing the route with the draft's edit page on `ready`. Add the quiet legacy-page line from `useOpenCaptures` above the Stories section. Turn "Add Story" in `ProfileHeader.tsx` into a two-item menu (advocate and above only). Verify with component tests for each state and control, the line's presence and absence, and the menu for advocate and admirer. Then run `just validate-frontend`
- [x] 10.4 [owner] Review the capture copy (picker, progress, waiting, failed, try again, legacy page line) against the product's warm register before merge

## 11. Web: sources panel and derived text (PR 11)
Depends on: 9; `story-attachments`' story detail attachments. Parallel with: 10, 13.

- [x] 11.1 [sonnet] Add `features/capture/components/SourcesPanel.tsx`: source pages in order, each with a "Read the transcription" toggle using `listDerivedTexts`. It is written so `recording-to-story` can add a player per source without changing the panel's layout. In `StoryEditPage`, when the story has `source` attachments:
  - wide screens: a `ResizablePanelGroup` with sources at 40% and text at 60%
  - below `md`: a "Show the pages" disclosure above the editor

  No other change to the page. Verify with component tests (with sources, without sources, mobile), and a Playwright scenario at 390 px asserting no horizontal scroll
- [x] 11.2 [sonnet] Add the same transcription toggle under each source page on the read page, inside A's source rendering. Verify with a component test, then run `just validate-frontend`

## 12. Teller preset (PR 12)
Depends on: 10; `story-told-by` merged. If this change reaches group 10 before `story-told-by` merges, move this group into `story-told-by`'s tasks instead.

- [x] 12.1 [sonnet] Store `createCapture`'s `teller` choice (the `story-told-by` D7 shape) in `teller_choice` after shape validation. In `make_draft`, pass it to `resolve_teller(db, story, author_id, choice)`; a refusal leaves the draft without a teller and is logged. Regenerate the contract and SDK. Verify with tests for a subject without an account with confirmation, `null` ("Me"), a person, a new person with confirmation, and a choice `resolve_teller` refuses (draft made, no teller). Run `just validate-backend`
- [x] 12.2 [sonnet] Add "Who wrote this?" to the capture page, defaulting to the legacy's subject, with "Me" and "Someone else" (B's person picker). Verify with component tests, then run `just validate-frontend`

## 13. Usage for existing model calls (PR 13 and PR 14)
Depends on: 7. Parallel with: 10, 11.

- [x] 13.1 [opus] PR 13:
  - In `app/services/ai_usage.py`, add `usage_scope(user_id, legacy_id, operation)` (a ContextVar) and `report_usage(provider, model, input_tokens, output_tokens)`. Rows are written on scope exit in a fresh short session, best-effort; failures are logged as `ai_usage.write_failed` and counted.
  - Have the Bedrock streaming path report input and output tokens, and LiteLLM/OpenAI request `stream_options.include_usage` and report.

  Verify with tests for:
  - one row per completed stream
  - a row with null tokens for an aborted stream
  - a ledger write failure that does not fail the stream
  - a nested scope that does not double-count

  Run `just validate-backend`
- [x] 13.2 [sonnet] PR 14: Wrap each call site in a scope with its operation name (design D8):
  - chat message and seed (`routes/ai.py`), which also fill `token_count` on the assistant message
  - rewrite
  - evolution
  - context extract
  - change summary
  - knowledge extraction
  - intent analysis
  - embeddings

  Verify with one test per call site that a row with the right operation, member and legacy is written. Run `just validate-backend`

## 14. Docs, rollout and verification
Depends on: 1–13.

- [x] 14.1 [haiku] Add a "Captures and background jobs" section to `apps/docs/docs/developer-guide/world-api.md` (operations, states, polling, retry, derived text, page limits). Add a short "Background jobs" paragraph to `CLAUDE.md`: the table, enqueue in the same transaction, registering a kind with priority, `max_concurrent` and `needs_provider`, periodic jobs, and `JOBS_WORKER_ENABLED`. Verify that `just docs-build` succeeds
- [x] 14.2 [main] In the compose stack, as an `advocate`, capture a real three-page handwritten letter. Record:
  - the time to draft
  - the draft body against the pages (unclear marks, no rewording)
  - the sources panel side by side and at 390 px
  - each page's transcription toggle
  - the draft absent from a second member's story list
  - Recorded 2026-12-07 (owner, local compose stack via `mosaic.m5.build-it.xyz`, three generated letter pages): draft in about 30 seconds; body matched the pages exactly; sources panel looked good; per-page transcription toggle present; draft correctly permissioned. The 390 px width was not recorded separately.
- [ ] 14.3 [main] Publish the draft as `private`. As a second member, record that they can read the story, its pages and their transcriptions. Record that before publishing, `listDerivedTexts` for those pages answered 404 and their snapshot answered 304
- [ ] 14.4 [main] Waiting:
  - Set `PAGE_READING_ENABLED=false` and restart core-api. Create a capture and record the waiting copy, then use "Write it myself" and record the draft with pages and an empty body.
  - Create a second capture, set the flag back to true, restart, and record that it reaches a draft with no action.

  Then force a failure by pointing `PAGE_READING_MODEL_ID` at an unknown model, create a capture, and record the failed copy. Restore the model and use "Try again", recording that the draft arrives
- [ ] 14.5 [main] Survival check. Create a five-page capture, and while it is `working`:
  - (a) `docker compose -f infra/compose/docker-compose.yml restart core-api`
  - (b) on a second capture, `docker compose -f infra/compose/docker-compose.yml kill -s SIGKILL core-api` and then `up -d core-api`

  For each, record the time until it resumed, that one draft exists, that each page has exactly one transcription, and the `jobs` rows' attempts
- [ ] 14.6 [main] Query `ai_usage_events` for the captures above and a chat message, and record the rows. Request a data export and record its `captures`, `derived_texts` and `ai_usage` sections. Delete one captured draft and record that the capture and pages remain
- [ ] 14.7 [main] Staging: run 14.2 with a real letter, then record the `page.read` ledger tokens per page with the estimated cost of the letter, `core_api_job_duration_seconds` and the task's CPU during the reading
- [ ] 14.8 [owner] Approve turning the worker on in production after reviewing 14.7
- [ ] 14.9 [haiku] Set `JOBS_WORKER_ENABLED: "true"` in `infra/config/runtime-env/prod.yaml`. Verify that `npx cdk synth --quiet` succeeds
- [x] 14.10 [main] Archive the change with `/opsx:archive` after the last PR merges
