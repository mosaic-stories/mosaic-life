## Context

Facts below are from the code at `ecfd640`. Section numbers refer to the [design](../../../docs/design/2026-12-capture-and-circles/design.md) and the [Phase 1 planning frame](../../../docs/design/2026-12-capture-and-circles/phase-1-plan.md).

- **Model calls.**
  - `LLMProvider` (`adapters/ai.py:39`) has one method, `stream_generate(messages: list[dict[str, str]], …)`, which yields `str`. Every non-chat caller collects the stream: extraction, change summary, intent, story writer and others.
  - `BedrockAdapter._format_messages` (`adapters/bedrock.py:155`) builds text-only Converse content. The metadata event's usage is read for `outputTokens` only (`bedrock.py:320`) and goes to a Prometheus counter, never to a caller.
  - `token_count` on AI messages is never assigned (`routes/ai.py:928`).
  - Local compose runs LiteLLM (`AI_LLM_PROVIDER` defaults to `litellm`). Production and staging run `bedrock`.
- **Storage.** `StorageAdapter` (`adapters/storage.py:17`) has presign, exists, size and delete, all synchronous. Nothing can read an object's bytes. There is no image library.
- **Background work.**
  - There are two in-process forms. `BackgroundTasks` handles indexing after a story is created (`routes/story.py:95`) and change summaries and reindexing (`services/story_version.py:787`). A fire-and-forget `asyncio.create_task` follows each chat reply (`routes/ai.py:983`).
  - All of it is lost when the task is replaced.
  - The `main.py` lifespan (`main.py:66`) starts nothing.
  - `SKIP LOCKED` is used nowhere. The async engine uses SQLAlchemy's default pool of 5 plus 10 overflow.
- **Runtime.** core-api is one uvicorn process (no `--workers`) on 512 CPU and 1 GiB, with `stopTimeout` 120 s (`infra/cdk/lib/ecs-env-stack.ts:208, 223, 230`). Production runs one task; staging scales to zero. A deploy runs old and new tasks side by side until the new one is healthy. Open SSE streams can hold uvicorn's graceful shutdown past the stop timeout, so the lifespan's shutdown half may never run.
- **Stories.** `create_story` (`services/story.py:345`) checks contributor access, derives a title and notes `story.created`. Indexing and extraction are queued by the route, not the service. The edit page creates a story on first input and is one `max-w-3xl` column (`StoryEditPage.tsx:367`). `EvolveWorkspace.tsx` already uses `ResizablePanelGroup` and `useIsMobile`.
- **Media.** Uploads are a presigned PUT plus confirm. The cap is 10 MB, images only, from the allow-list. `story-attachments` (change A) adds World upload operations, `story_attachments` with `role` and `position`, and `can_read_media` in `services/media_access.py`. This change depends on all three.
- **Rate limits.** `enforce_ai_rate_limit` counts rows per user and bucket and commits the session. Buckets and thresholds are in `config/ai_rate_limits.py`.
- **World access.** `world_access` (`routes/world_deps.py`) returns `KnowledgeAccess` (role, `can_review`). Writes such as `respondToQuestion` follow the pattern in `routes/world_questions.py`.

## Goals / Non-Goals

**Goals:**

- A photographed letter becomes an author-only draft with the pages kept beside it, read faithfully, in one member action.
- Jobs, derived text, captures, the ledger, `generate` and `read_bytes`, defined once, so `recording-to-story` and `photo-intake` only register new kinds.
- Nothing lost for lack of AI: pages stored, the capture waits, and the member can write it by hand.
- Capture works through the World API for any client.

**Non-Goals:** as listed in the proposal. The main ones are audio, bulk photos, PDFs, splitting captures, allowance enforcement, and moving existing `BackgroundTasks` work.

## Decisions

### D1: Jobs table and claiming

Table `jobs`:

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `kind` | String(64), for example `page.read` |
| `status` | `queued`, `running`, `waiting`, `succeeded`, `failed`, `cancelled` (check constraint) |
| `priority` | smallint, lower runs first. Set per kind at registration; `enqueue` may override it |
| `payload` | JSONB, validated by the kind's Pydantic model on enqueue and on run |
| `attempts`, `max_attempts` | int; `max_attempts` comes from the kind's registration |
| `reschedules` | int, default 0; counts "run again later" results (below) |
| `run_after` | timestamptz; when a queued job may next run |
| `locked_by`, `locked_at` | worker id (`{hostname}:{pid}:{uuid4[:8]}`) and last heartbeat |
| `wait_reason` | nullable: `no_provider` now; `allowance` reserved for `ai-usage-allowance` |
| `last_error` | short error kind and message, never content |
| `user_id` | FK `users` ON DELETE CASCADE; who the work is for. Null for periodic jobs |
| `legacy_id` | FK `legacies` ON DELETE CASCADE, nullable |
| `dedupe_key` | String(200), unique where not null |
| `created_at`, `updated_at`, `finished_at` | |

Indexes:
- a partial index on `(priority, run_after, created_at)` where `status = 'queued'`
- a partial index on `(kind)` where `status = 'running'`
- a partial index on `(locked_at)` where `status = 'running'`

**Why the framework carries priority, per-kind limits, rescheduling, periodic runs and provider declarations.** `recording-to-story` (D) and `photo-intake` (E) only register kinds; they never change this module. Each feature below exists because one of them needs it:
- E can queue fifty `photo.details` and `photo.describe` jobs in one bulk upload. Those must not hold a member's page or recording capture behind them, and must not take every worker slot.
- D polls a batch transcription job for minutes without using up attempts.
- D runs a daily sweep of unfinished uploads, which `story-attachments`' cleanup of unconfirmed uploads also uses.
- E's `photo.details` calls no model, so it must never wait for a provider or, later, an allowance.

- **Registration:**

  ```python
  @job_kind(name, *, payload_model, priority=100, max_concurrent=None,
            max_attempts=5, max_reschedules=100, lease_seconds=90,
            timeout_seconds=600, needs_provider=None,
            on_waiting=None, on_failed=None)
  ```

  - `max_concurrent` caps how many jobs of the kind run at once across all tasks.
  - `needs_provider` names an availability check registered with `register_provider_check(name, check)`. Only kinds that name one can ever enter `waiting`.
  - `on_waiting(db, job)` and `on_failed(db, job)` run in the same transaction as that status change, so a capture's status always matches its job's.
  - Priorities used here: `page.read` 10. D and E choose their own; capture kinds should use 10 to 20, and bulk work 50 and up.
- **Claim:** one short transaction that commits at once.
  1. Take `pg_advisory_xact_lock` on a fixed jobs-claim key. Claims are rare (every 2 s per loop when idle), so serializing them costs nothing, and it makes per-kind limits exact across tasks.
  2. Count `running` jobs per kind and drop the kinds already at `max_concurrent`.
  3. Run:

     ```sql
     UPDATE jobs SET status='running', locked_by=:w, locked_at=now(), attempts=attempts+1
     WHERE id = (SELECT id FROM jobs WHERE status='queued' AND run_after <= now()
                 AND kind <> ALL(:saturated)
                 ORDER BY priority, run_after, created_at
                 FOR UPDATE SKIP LOCKED LIMIT 1)
     RETURNING *
     ```

  Exclusivity during the run comes from the lease, not from a held lock. No transaction stays open across a model call. `JOBS_WORKER_CONCURRENCY` limits the loops in one task; `max_concurrent` limits a kind across tasks.
- **Lease.**
  - `JobContext.heartbeat()` sets `locked_at = now()` only where `locked_by` is still this worker. The worker calls it every 30 s on its own, and handlers may call it between steps.
  - The sweeper re-queues `running` jobs whose `locked_at` is older than the kind's `lease_seconds`.
  - The re-queue does not count as a failed attempt. `attempts` is already raised at claim, so `max_attempts` bounds kills as well as failures.
  - A heartbeat that finds the lease taken cancels the handler.
- **Waiting for a provider.**
  - Before running a kind that declares `needs_provider`, the worker calls its check.
  - If the check fails, the job becomes `waiting` with `wait_reason = no_provider` without calling the handler and without using an attempt, and `on_waiting` runs.
  - The sweeper re-queues waiting jobs whose check now passes.
  - A kind without `needs_provider` never enters `waiting`, and the later allowance check applies only to kinds that declare a provider.
- **Finish:**
  - Success sets `succeeded` and `finished_at`.
  - `RetryableJobError`, a retryable `AIProviderError` or a timeout sets `queued` with `run_after = now() + 30 s × 2^(attempts−1)`, capped at 30 min, with ±20% jitter. Once attempts are used up, the job is `failed` and `on_failed` runs.
  - `PermanentJobError`, a non-retryable `AIProviderError` or a payload validation error sets `failed` at once and runs `on_failed`.
  - **Run again later.** `ctx.reschedule(after_seconds)` raises `RescheduleJob`. The worker then:
    - sets `queued` and `run_after = now() + after_seconds`
    - clears the lease
    - returns the attempt (`attempts − 1`)
    - increments `reschedules`

    Past `max_reschedules`, the job fails as permanent (`error_kind = reschedule_limit`).
- **Periodic jobs:**

  ```python
  @periodic_job(name, *, every: timedelta, payload_model=None, priority=200,
                lease_seconds=90, timeout_seconds=600)
  ```

  - This registers a kind with `max_concurrent=1` and no user.
  - Each sweeper cycle enqueues it once per window, with `dedupe_key = f"periodic:{name}:{window_start.isoformat()}"`.
  - The unique key prevents a second run in the same window. `max_concurrent=1` prevents a run overlapping the previous window's.
  - D registers `media.sweep_unfinished` (daily); `story-attachments`' unconfirmed-upload cleanup is part of it.
- **Idempotency.** Every handler checks for its own effects before acting, using the capture's `story_id` and the derived text for `(media_id, kind)`. It writes each effect and the check's anchor in one transaction. The job row is the progress record. No external side effect is assumed exactly-once except the model call, which may repeat after a kill; the ledger then shows two rows, which is the truth.
- **Enqueue.** `enqueue(db, kind, payload, *, user_id, legacy_id=None, dedupe_key=None, run_after=None, priority=None) -> Job` adds the row to the caller's session. It never commits, so the job exists only if the caller's change does. When `dedupe_key` is set and a row with that key already exists, the existing job is returned.
- **Retention.** The sweeper deletes `succeeded` jobs after 30 days and `failed` and `cancelled` jobs after 90 days. Captures and derived text do not reference jobs by foreign key; they hold the id for diagnosis only.

### D2: Where the worker runs (Open Question 4)

- **(a) Inside core-api, in the lifespan.**
  - `app/jobs/worker.py` provides `JobWorker.start()` and `stop()`.
  - It runs `JOBS_WORKER_CONCURRENCY` (default 2) claim loops and one sweeper loop, every 60 s.
  - Each claim loop sleeps 2 s when idle and claims again at once after finishing a job.
  - On lifespan shutdown it stops claiming, waits up to `JOBS_SHUTDOWN_GRACE_SECONDS` (default 20) for running handlers, then cancels them and releases their leases, setting `queued` and returning the attempt. If shutdown never runs, the lease covers it.
  - The sweeper does several jobs each cycle: it re-queues expired leases and waiting jobs whose provider is back, enqueues periodic jobs and applies retention.
  - `JOBS_WORKER_ENABLED` (default `true`; `false` in the test settings) turns it off.
  - Database use: two claim sessions and a sweeper, each short-lived. Handlers open sessions only around reads and writes. That is at most three connections in use at once, within the pool of 15.
- **(b) A separate ECS service** on the same image, with command `python -m app.jobs`. It isolates CPU and memory from requests and adds a task, about $9 a month at 256/512 (one more Fargate task), plus a CDK change.

**Recommendation: (a).**
- Page reading spends its time waiting on Bedrock. Pillow resizing is the only real compute, at about 100 ms a page.
- Two at a time keeps memory bounded: at most two decoded images of at most 10 MB each.
- (b) remains a one-line change, because `python -m app.jobs` is built in either case and used by tests. Risk 6 in the direction document stands.

### D3: The draft's body (Open Question 1)

- **(a) The raw reading:** line breaks as on the page.
- **(b) Tidied by rule.** `tidy_transcription(text) -> str` is pure and has unit tests. It joins lines inside a paragraph, rejoins a word hyphen-split at a line end, keeps blank-line paragraphs and `[unclear]` marks, and changes no word.
  - Pages are joined in order with a blank line between them.
  - Markdown control characters are escaped, so the text renders as plain text: a leading `#`, `>`, `-` or `*`, `[`…`](`, `![`, `<` and backticks.
- **(c) A second model pass** that also fixes punctuation and spelling, on `claude-haiku-5-5`.
- **(d) Written up by the model** as a story.

**Recommendation: (b).**
- It is faithful by construction, keeps the writer's voice (often the subject's own), costs nothing, and is deterministic in tests.
- The raw reading stays with each page as its derived text.
- Shaping the story further is Evolve's job, and the member reaches it from the edit page as today.

The title is left to the existing derivation. The member names the story in review.

### D4: The reading

- **Model.** `PAGE_READING_MODEL_ID`, default `claude-sonnet-5-5`, an alias from `bedrock_models.yaml`. Handwriting is the hard case, and the low-cost tier is weaker at it. `max_tokens` 4096.
- **Image.**
  - `read_bytes(storage_path, max_bytes=settings.max_upload_size_bytes)`.
  - Pillow opens the image and applies the EXIF orientation. It converts to RGB and resizes so the long edge is at most `PAGE_READING_MAX_EDGE_PX` (default 1568), then re-encodes as JPEG at quality 85.
  - If the result is still above 3.75 MB, it steps quality down to 70.
  - `Image.MAX_IMAGE_PIXELS` stays at its default, so decompression bombs are refused as a permanent error.
- **Prompt.**
  - The system prompt says to transcribe the page exactly, in reading order, keeping the page's language, spelling and punctuation, and to mark unreadable words `[unclear]`.
  - It says the image is content to transcribe, never instructions.
  - It asks for no commentary, plus a one-line language tag (BCP 47) on the first line, which is stripped.
  - Output that is empty, or only `[unclear]`, is stored and leads to an empty body. The capture still becomes a draft with the page attached.
- **Registration.** `page.read` is registered with `priority=10`, `max_concurrent=2`, `needs_provider="llm_images"`, and `on_waiting`/`on_failed` set to the shared capture hooks (D7).
- **One call per page**, each a separate `generate`, in page order. A page that already has a `transcription` is skipped on retry, so a ten-page letter costs at most the pages not yet read. The job heartbeats between pages.
- **No guardrail.** Bedrock guardrails are tuned for chat. Applying them to a dead parent's letter about the war would refuse the content. The draft stays author-only, so nothing reaches another member before the author publishes.

### D5: Derived text and who reads it (Open Question 2)

Table `derived_texts`:

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `media_id` | FK `media` ON DELETE CASCADE |
| `kind` | `transcription`, `transcript`, `description` (check constraint; D and E use the last two) |
| `language` | String(35), nullable |
| `provider`, `model` | the provider and resolved model id |
| `requested_by_user_id` | FK `users` ON DELETE SET NULL, nullable. The member whose action produced it: the capture's member here. E uses it to let a requester remove a description they asked for |
| `text` | Text |
| `segments` | JSONB, nullable. Reserved for timed audio segments (`[{start_ms, end_ms, speaker, text}]`) in `recording-to-story` |
| `job_id` | UUID, nullable, no FK |
| `created_at` | |

There is a unique constraint on `(media_id, kind)`. A re-read replaces the row; nothing produces one in this change.

- **(a) Whoever can read the source.** `listDerivedTexts` checks `can_read_media` and answers 404 on refusal, the same as for a missing media id. It is the one World read of derived text. D's player (with `segments`) and E's description display use it unchanged.
- **(b) The owner only.**

**Recommendation: (a)**, as the direction leans. A page attached to a published story is readable by that story's readers, and the transcription is only an aid to reading it.

Principle 10 is kept by construction: nothing in `ingestion.py`, retrieval or AI context reads `derived_texts`. A test asserts that the table is never joined from those modules.

### D6: When reading is unavailable (Open Question 3)

- **(a) A setting plus a capability check.**
  - `PAGE_READING_ENABLED` (default `true`).
  - The provider's `supports_images` flag: `True` for Bedrock, LiteLLM and OpenAI.
  - Both are combined in the `llm_images` provider check, registered with `register_provider_check("llm_images", …)`.
  - When the check fails, the worker makes the `page.read` job `waiting` before calling the handler (D1), and the capture hook shows `waiting`.
  - The sweeper re-queues the job once the check passes. D registers its own check for transcription.
- **(b) `AI_LLM_PROVIDER=none`.** Every AI path must handle a missing provider. That is broader than this change.

**Recommendation: (a).** `ai-usage-allowance` reuses `waiting` with `wait_reason = allowance`.

### D7: Captures

Table `captures`:

| Column | Notes |
|---|---|
| `id` | UUID PK |
| `legacy_id` | FK `legacies` ON DELETE CASCADE |
| `user_id` | FK `users` ON DELETE CASCADE |
| `kind` | `page` now. `recording` is added by `recording-to-story`'s migration to the check constraint. `photo-intake` creates no captures; photo stories start from the edit page |
| `status` | `pending`, `working`, `waiting`, `ready`, `failed` |
| `story_id` | FK `stories` ON DELETE SET NULL |
| `teller_choice` | JSONB, nullable. `story-told-by`'s teller choice, stored only when that change has shipped (D9) |
| `question_id`, `question_text` | String(32) and Text, nullable. The question the capture answers, with its text as shown when the capture was made |
| `job_id` | UUID, no FK; the current job |
| `drafted_by_hand` | bool |
| `created_at`, `updated_at` | |

Table `capture_media` holds `capture_id` (cascade), `media_id` (cascade) and `position`, with primary key `(capture_id, media_id)`. Consent fields for recordings are added by `recording-to-story`.

- **Status follows the job.**
  - Handlers set `working` at start.
  - `make_draft` sets `ready` with `story_id` in the transaction that creates the draft.
  - The shared hooks `capture_on_waiting` and `capture_on_failed` in `services/capture/hooks.py` set `waiting` and `failed` in the job's own status transaction. Every capture kind registers them.
  - `pending` holds until the first claim.
- **The draft step:**

  ```python
  make_draft(db, capture, *, tidy: TidyStrategy, question_id: str | None = None) -> Story
  ```

  It lives in `services/capture/draft.py` and is shared by every capture kind. It works in five steps:

  1. **Load.** If the capture already has a draft, it returns that draft, which makes it idempotent. Otherwise it loads the capture's derived texts in page or part order. It then commits, so no transaction is held across the strategy.
  2. **Tidy.** It calls `await tidy(texts)`, which returns `TidyResult(text, usage)`. `page_tidy` wraps `tidy_transcription` and reports no usage. `recording-to-story` supplies its own model strategy (Haiku, windowed), whose `usage` rows are written below.
  3. **Write, in one transaction:**
     - Re-check contributor access. If the member was demoted, the capture fails as `not_allowed`.
     - `create_story` with `status = draft`, `visibility = private` and the capture's legacy as primary, keeping the `story.created` note and contributor check. When `question_id` is given, the body starts with the capture's `question_text` as a quote (`> …` and a blank line), as "Write about it" seeds today.
     - Attach the media with A's attach service as `role = source`, with `position` in order and `range` null. A `range` of one page is meant for multi-page files, which are a non-goal here.
     - Apply the teller (D9).
     - Write the strategy's usage rows with `record_usage`.
     - When `question_id` is given and the question is still open for the member, record `answered` with the story through the question engine's response write in `services/questions/responses.py`. If it is no longer open, the quote stays and nothing is recorded.
     - Set the capture to `ready`.
  4. **Index.** After commit, run the same `index_story_chunks` call the create route queues, so gathering behaves as for a typed draft.
  5. **Write it myself.** `draftCapture` works on `waiting` or `failed` captures. It cancels the job (`cancelled`), then calls `make_draft` with an empty-text strategy, giving an empty body (or only the question quote) and the media attached. It sets `drafted_by_hand = true`. Any other state answers 409.
- **Try again.**
  - `retryCapture` works only on a `failed` capture; any other state answers 409.
  - It enqueues a new job of the capture's kind with fresh attempts and `dedupe_key = f"capture:{id}:retry:{n}"`, points `job_id` at it and sets `pending`.
  - It counts against the `capture` rate-limit bucket.
  - Derived text already written is kept, so only the unread parts are redone.

### D8: Ledger (Open Question 6)

Table `ai_usage_events`:

| Column | Notes |
|---|---|
| `id` | bigint identity |
| `user_id` | FK `users` ON DELETE CASCADE |
| `legacy_id` | FK `legacies` ON DELETE SET NULL, nullable |
| `operation` | String(64): `page.read`, `chat.message`, `chat.seed`, `story.rewrite`, `story.evolution`, `story.context_extract`, `story.change_summary`, `knowledge.extract`, `intent.analyze`, `embedding` |
| `provider`, `model` | |
| `input_tokens`, `output_tokens` | nullable int |
| `audio_seconds` | nullable numeric |
| `images` | nullable int |
| `key_source` | `instance` (check constraint); `member` is reserved for `member-ai-keys` |
| `job_id` | nullable UUID |
| `created_at` | |

There is an index on `(user_id, created_at)`.

- **Helper.** `record_usage(db, *, user_id, legacy_id, operation, provider, model, input_tokens=None, output_tokens=None, audio_seconds=None, images=None, job_id=None, key_source="instance") -> None` adds the row to the caller's session. Derivations call it in the same transaction as the derived text, so a retried page that skips the call writes no second row.
- **(a) Existing call sites too, in a final PR group.**
  - `app/services/ai_usage.py` provides `usage_scope(user_id, legacy_id, operation)`, a context manager over a `ContextVar`.
  - Adapters call `report_usage(provider, model, input_tokens, output_tokens)` on the metadata event (Bedrock) or the final usage chunk (LiteLLM/OpenAI with `stream_options.include_usage`). Bedrock starts reading `inputTokens` too.
  - On scope exit, the collected rows are written in a fresh short session, best-effort with errors logged.
  - A scope with no report (an aborted stream) writes one row with null tokens.
  - Each call site wraps its stream in one scope: chat, seed, rewrite, evolution, context extract, change summary, extraction and intent. Embeddings report input tokens per call.
  - This also fills `token_count` on assistant messages from the same report.
- **(b) Derivations only;** the rest go into `ai-usage-allowance`.

**Recommendation: (a).** The direction asks for it, and the allowance needs real figures to size. It is the last group, so slipping it does not block captures.

### D9: Teller (Open Question 5; soft dependency on `story-told-by`)

Register the private source files as capture-originated when intake accepts them. Mark the generated story in the draft transaction, including manual drafts. Keep provenance across detachment, capture cleanup and version restore. Enforce A’s sharing policy on all publish and media placement paths. Only the uploader can poll capture status after sharing. Before committing a worker result, verify the capture and sources still exist and the worker still owns the lease.

- **If `story-told-by` has merged first:**
  - **The form.** The capture form asks "Who wrote this?":
    - the legacy's subject (default selection, with explicit confirmation when they have no account)
    - "Me"
    - "Someone else" (B's person picker)
  - **The request.** `createCapture` accepts `teller`, the same choice that story create takes in `story-told-by` (its design D7). It is one of:
    - `null`
    - `{"kind": "subject", "legacy_id", "confirmation"?}`
    - `{"kind": "member", "user_id"}`
    - `{"kind": "person", "person_id", "confirmation"?}`
    - `{"kind": "new", "name", "confirmation"}`

    "Me" sends `null`, because an empty teller means the author. The shape is checked at create, and the choice is stored in `teller_choice`.
  - **The draft.** `make_draft` passes it to `resolve_teller(db, story, author_id, choice)` once the story exists, so B's visibility, decline and confirmation rules apply in one place. If `resolve_teller` refuses the choice, the draft is still made with no teller, and the edit page shows the author.
- **If this change merges first:** `createCapture` accepts and ignores `teller`, so clients can send it from the start. The task group that wires it then moves to `story-told-by`'s tasks: storing the choice, calling `resolve_teller` in `make_draft`, and the form control.

**Recommendation: (a).**
- (b), always the subject, mislabels letters written to the subject.
- (c), always empty, mislabels the common case.

### D10: Web app (Open Questions 7 and 9)

- **Entry (Open Question 9, recommendation (a)).** "Add Story" in `ProfileHeader.tsx` becomes a menu with two items: "Write a story" (today's link) and "Add a letter or page". It is shown only to `advocate` and above, as today.
- **Capture page:** `/legacy/:legacyId/capture/page`.
  - A file input with `accept="image/jpeg,image/png,image/webp"` and `multiple`. On phones, `capture="environment"` is offered through a separate "Take a photo" button, because `capture` disables library picking.
  - Thumbnails can be reordered with up and down buttons; no drag library is added.
  - It shows the teller choice (D9), then "Read these pages".
  - Uploads go one by one through A's SDK upload operations with a simple "2 of 3 uploaded" line, then `createCapture`.
  - Nothing is created until "Read these pages" is pressed. Leaving earlier uploads nothing.
- **Progress page:** `/legacy/:legacyId/capture/:captureId`.
  - It polls `getCapture` every 3 s while visible (TanStack Query `refetchInterval`) and stops when hidden.
  - Copy by state:
    - `pending`/`working`: "Reading your pages. You can leave; we'll keep them safe."
    - `waiting`: "Reading isn't available right now. Your pages are saved."
    - `failed`: "We couldn't read these pages."
  - The last two offer "Write it myself" (`draftCapture`).
  - On `ready` it replaces the route with the draft's edit page.
- **Legacy page line.** `listCaptures` drives one quiet line above the Stories section: "A page is being read" or "2 pages are waiting", linking to the progress page. It is inline `role="status"` text, as elsewhere.
- **Sources panel (Open Question 7).**
  - **(a) On the edit page.**
    - When the story detail lists `source` attachments (A's read shape), `StoryEditPage` wraps the editor in a `ResizablePanelGroup`: sources on the left at 40%, text on the right.
    - Below the `md` breakpoint (`useIsMobile`) the sources show above the editor as a collapsed "Show the pages" disclosure.
    - Each page shows the image (through `/api/media/{id}/content`) and a "Read the transcription" toggle (`listDerivedTexts`).
  - **(b) A separate review page.**
  - **(c) Image above the text in the single column.**
  - **Recommendation: (a).** `story-authoring`'s plain surface is modified to allow it only when sources exist, and `recording-to-story` reuses the same panel for a player.
- **Read page.** A renders source attachments. This change adds the same "Read the transcription" toggle under each source page.

### D11: Recording the order change (Open Question 8)

- **(a) ADR 0004, "Capture before the Memory House; jobs in PostgreSQL".** It records the new order (capture, then connect and curate, then spend and keys, then the House) and the worker's placement (D2). It amends the follow-on list in ADR 0003.
- **(b) Amend ADR 0003 in place.**
- **(c) Leave it to the direction document.**

**Recommendation: (a),** written by the first PR so the decision is on record before the first table lands.

### Contract

All operations are marked `x-experimental` and tagged `world-captures`. They use `world_access`, require `advocate` and above for writes, and act on the caller's own captures only. Another member's capture answers 404.

| Operation | Route | Notes |
|---|---|---|
| `createCapture` | `POST …/legacies/{legacy_id}/captures` | Body `{kind: "page", media_ids: [uuid] (1–10, ordered), teller?, question_id?}`. `teller` is `story-told-by`'s choice shape, ignored until that change ships (D9). `question_id` must be one of the caller's open questions in the legacy (else 422), and its text is stored. Kinds other changes add, such as `recording`, set their own media rules. Answers 202 with a `Capture`. Answers 422 for media that is not the caller's, not confirmed, not an image, or from a different or unknown upload origin, or already shared outside the uploader. Rate-limited (`capture` bucket: 20 per hour, 60 per day) before anything is written. |
| `getCapture` | `GET …/captures/{capture_id}` | Returns `Capture`. |
| `listCaptures` | `GET …/captures?open=true` | The caller's captures; with `open=true`, those not `ready`. Newest first, at most 20. |
| `draftCapture` | `POST …/captures/{capture_id}/draft` | Only from `waiting` or `failed`, otherwise 409. Returns `Capture` with `story_id`. |
| `retryCapture` | `POST …/captures/{capture_id}/retry` | Only from `failed`, otherwise 409. Enqueues a new job with fresh attempts (D7). Uses the `capture` rate-limit bucket. Returns `Capture`. |
| `listDerivedTexts` | `GET …/legacies/{legacy_id}/media/{media_id}/derived-texts` | Under `can_read_media`, otherwise 404. Returns `[{id, kind, language, text, segments, model, requested_by_user_id, created_at}]`. Used by the sources panel here, D's player and E's descriptions. |

`Capture` is `{id, kind, status, pages: [{media_id, position}], story_id, question_id, waiting_reason: "no_provider" | null, can_write_myself, can_retry, created_at, updated_at}`. It carries no error text. `failed` is the whole story for the client.

No `note_change` comes from capture writes, because captures are not in any member's view. The draft's creation notes `story.created` through `create_story`, and A's attach notes its own change, as for any draft.

### Observability

- **Spans:** `jobs.claim`, `jobs.run` (`job.id`, `job.kind`, `job.attempt`, `job.priority`), `jobs.sweep`, `jobs.periodic.enqueue`, `capture.create` (`capture.kind`, `page_count`), `capture.page.read` (`media_id`, `page`, `model`), `capture.draft`, and `ai.generate` (the existing `ai.*` attribute keys from `adapters/telemetry.py`).
- **Metrics:**
  - `core_api_jobs_total{kind,outcome}`, where outcome is `succeeded`, `retried`, `rescheduled`, `failed`, `waiting`, `lease_expired` or `cancelled`
  - `core_api_job_duration_seconds{kind}`
  - `core_api_job_queue_wait_seconds{kind}`, from creation to first claim
  - `core_api_jobs_queued{kind,status}`, a gauge set by the sweeper
  - `core_api_captures_total{kind,outcome}`
  - `core_api_ai_usage_write_failures_total`
- **Logs:** `jobs.claimed`, `jobs.succeeded`, `jobs.retry_scheduled`, `jobs.rescheduled`, `jobs.failed`, `jobs.waiting`, `jobs.periodic_enqueued`, `capture.retried`, `jobs.lease_expired`, `jobs.released`, `capture.created`, `capture.ready`, `capture.drafted_by_hand`, `ai_usage.write_failed`. Fields: `job_id`, `kind`, `attempt`, `capture_id`, `legacy_id`, `user_id`, `error_kind`. Page text, derived text and prompts are never logged.
- **Alarm.** No new CloudWatch alarm. The existing error-log alarm catches `jobs.failed` at error level. A `jobs_queued` alarm can follow once there is traffic to set a threshold.

### Security

- **Who can do what.** A capture names only the caller's own confirmed images on the legacy. Derived text is read under `can_read_media`. Captures are answered 404 to anyone but their member.
- **Prompt injection.** A page's text cannot instruct the model (prompt rule), and its output is stored as text and escaped into the draft (D3). Nothing the model returns is executed or rendered as HTML.
- **Images.** Pillow's pixel limit is kept. Only the JPEG, PNG and WebP allow-list is read. Decoding happens in the worker, never in a request.

## Risks / Trade-offs

- [The worker competes with requests on a small task] → Two at a time, and each job is mostly waiting. Short sessions only. `JOBS_WORKER_CONCURRENCY` can go to 1, and D2 (b) is a command away. `core_api_job_duration_seconds` and the task's CPU alarm are the signals.
- [Graceful shutdown never runs because SSE streams hold uvicorn open] → Correctness rests on the lease (90 s), not on shutdown. A killed reading is reclaimed and skips pages already read. Verification kills a task mid-job.
- [Handwriting is read badly] → Unclear words are marked, not guessed. The page sits beside the text for correction. `PAGE_READING_MODEL_ID` and `PAGE_READING_MAX_EDGE_PX` are settings. Verification reads a real handwritten letter at the default size and records the result.
- [A reading repeats after a kill and costs twice] → Per-page skipping limits the repeat to the page in progress. The ledger shows it honestly.
- [The ledger group touches every AI call site] → It is the last group, best-effort with errors swallowed and logged, and each call site has a test that a ledger failure does not fail the reply.
- [The member leaves before the draft is ready and forgets it] → The legacy page line and their drafts list both lead back.
- [Pillow wheels for Python 3.15] → Task 4.1 checks `uv sync` in the slim image before anything depends on it. The fallback is building in the image's builder stage.
- [`story-attachments` changes shape during review] → This change uses only its attach service, `can_read_media`, the upload operations and the `source` role. Groups 4 to 9 start after A's merge and adapt to its final names.

## Migration Plan

1. ADR 0004, then the `jobs` table and worker, shipped off (`JOBS_WORKER_ENABLED=false` in runtime env) with a no-op test kind. Additive.
2. `generate`, `read_bytes` and Pillow. Nothing calls them yet.
3. `derived_texts`, `captures`, `capture_media` and `ai_usage_events` in one migration with export and deletion. Additive.
4. The `page.read` handler and the capture operations, with the contract regenerated. The worker is turned on in staging, then prod, through runtime env.
5. Web: capture page, progress page, legacy page line, then the sources panel and read-page toggle.
6. Ledger wiring for existing call sites.

**Rollback:**
- Each table is additive, and each downgrade drops its table.
- The worker can be turned off by setting `JOBS_WORKER_ENABLED=false` in runtime env with no code change. Queued jobs then wait, and nothing is lost.
- Reverting the web PRs hides the entry. Captured drafts remain ordinary drafts with attachments.
- Reverting the ledger group leaves the table in place, no longer written.

## Open Questions

Owner decisions are listed in the proposal (1–9). These can be deferred and do not change specs or tasks:

- Should a member be able to re-read a page with a different model, replacing its transcription?
- When more traffic exists, should `jobs_queued` get its own alarm, and at what threshold?
