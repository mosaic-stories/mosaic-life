## Why

Many of the stories families keep are already written down: a letter from a grandmother, a page of a diary, a note in a recipe book. Today the only way in is to retype them. [Capture, Tellers and Circles](../../../docs/design/2026-12-capture-and-circles/design.md#capture) makes capture the first phase of the next direction, and this change is its first AI step: a photographed page becomes a story draft, with the page kept beside it. It also builds the pieces every later capture needs. These are a durable jobs table ([ADR 0003 decision 9](../../../docs/adr/0003-postgres-knowledge-store.md#decision)), derived text kept with its source, a model call that can take an image, and the usage ledger the design asks for "from the first job". The [Phase 1 planning frame](../../../docs/design/2026-12-capture-and-circles/phase-1-plan.md) names this change C. `recording-to-story` and `photo-intake` build on it.

## What Changes

- **Add a letter or page.** On the legacy page, a contributor chooses "Add a letter or page", photographs or picks one to ten page images, puts them in order and sends them. The pages use the private World upload path. Capture validates the caller, confirmation and stored upload origin independently of gallery membership. A captured draft starts author-only and offers the named-legacy sharing flow from `story-attachments`. A **capture** records the request.
- **Reading in the background.** A `page.read` job reads each page with the model's image input and stores what it says as **derived text** (`transcription`) beside that page. The text is faithful: no rewording, unreadable words marked. With no reading available, the pages are still kept and the capture waits (Open Question 3).
- **The draft.** When reading finishes, the server opens an author-only draft whose body is the pages' text, lightly tidied without rewording (Open Question 1). The pages are attached as its `source`. The member lands on the edit page with the page beside the text. If `story-told-by` has shipped, the capture asks who wrote the page and presets the teller, defaulting to the legacy's subject (Open Question 5).
- **Write it myself, or try again.** A waiting or failed capture can become a draft with the pages attached and an empty body, so nothing is lost for lack of AI. A failed capture can also be tried again.
- **Derived text visibility.** Whoever can read a page can read its text, through `can_read_media` from `story-attachments`. Knowledge is still gathered only from the story, never from the derived text (Open Question 2).
- **Jobs.** A `jobs` table in PostgreSQL, claimed with `FOR UPDATE SKIP LOCKED` by a loop inside core-api. Jobs survive a deploy, retry with backoff, and recover from a killed task through a lease (Open Question 4). Kinds declare a priority, a concurrency limit, whether they need a provider, and may ask to run again later; periodic jobs run once per window. Other changes register their own kinds and never edit the framework.
- **A model call that takes images and reports usage.** The LLM provider protocol gains a non-streaming `generate` that accepts text and image parts and returns text with token usage. Streaming callers are unchanged.
- **Usage ledger.** Every derivation writes an `ai_usage_events` row: who triggered it, the legacy, the operation, provider, model and units. Nothing reads it to enforce anything yet. Existing chat, rewrite, evolution and extraction calls also write rows, in their own PR group (Open Question 6).
- **Capture in the contract.** Creating, reading and listing one's own captures, drafting one by hand, trying one again, and reading a media item's derived text are World API operations. A capture may answer a question and may name its teller with `story-told-by`'s choice. The web app uses them through the SDK, and a client that is not a browser can do the same.
- **Rate limit.** Creating a capture joins the per-user frequency limits.
- **The edit page shows its sources.** When a story has `source` attachments, the edit page shows them beside the text on wide screens and above it, folded, on narrow ones (Open Question 7). Otherwise the page is unchanged.
- **ADR.** A short ADR 0004 records the new order after the question engine and the in-process jobs worker (Open Question 8).

## Capabilities

### New Capabilities

- `background-jobs`: durable background work. Enqueue with the change that asks for it, run once, retry with backoff, survive deploys and killed tasks, wait when a provider is missing, retention, and observability.
- `story-capture`: captures of the `page` kind. Who may capture, page limits, the reading, the server-made draft, waiting and "write it myself", the member's own capture list, the contract operations, export and deletion. `recording-to-story` adds the `recording` kind. `photo-intake` creates no captures.
- `derived-text`: text a machine made from a source. Kinds, faithfulness, who can read it, that it is never a knowledge source, export and deletion.
- `ai-usage-ledger`: a record of every model call and derivation, with who triggered it and what it used. Written, not enforced. Export and deletion.

### Modified Capabilities

- `story-authoring`: the plain edit surface may show the story's source attachments beside the text. A new requirement covers drafts the server makes from a capture, as an exception to create-on-first-input.
- `ai-rate-limiting`: creating a capture joins the endpoints under per-user frequency limits.

`story-access` is not modified: a captured draft is an ordinary draft. `world-contract` is not modified: its requirements already cover new operations.

## Impact

- **Backend.**
  - New: `app/jobs/` (table model, enqueue, worker, registry, sweeper), `app/models/{job,capture,derived_text,ai_usage}.py`, `app/services/capture/` (create, `page.read` handler, tidy, draft), `app/services/ai_usage.py`, `app/routes/world_captures.py`.
  - Changed:
    - `adapters/ai.py`, `adapters/bedrock.py`, `adapters/litellm.py` and `adapters/openai.py` gain `generate`.
    - `adapters/storage.py` gains `read_bytes`.
    - The `main.py` lifespan starts and stops the worker.
    - `config/settings.py` gains the jobs and page-reading settings.
    - `config/ai_rate_limits.py` gains a capture bucket.
    - The export in `services/settings.py` gains captures, derived text and usage.
  - Two migrations: one for `jobs`, and one for the capture, derived-text and usage tables.
- **Dependencies.** Pillow, for resizing page images to the model's limits.
- **AI.** One vision call per page on `claude-sonnet-5-5` (configurable). Its prompt treats the page as content to transcribe, never as instructions. No guardrail is applied to transcription, because letters about war, illness and death are the content.
- **Contract.** Six new experimental operations in `contracts/world-v1.openapi.json` and regenerated `apps/web/src/sdk/world/schema.d.ts`. Additive.
- **Web.**
  - New `features/capture/` (page picker, ordering, waiting screen, in-progress line on the legacy page).
  - The "Add Story" button in `ProfileHeader.tsx` becomes a two-item menu.
  - `StoryEditPage` gains a sources panel using the resizable-panel pattern from `EvolveWorkspace`.
  - The read page shows a page's text under the page.
- **Infra.** No new service. Runtime env gains the jobs and page-reading settings. The worker shares core-api's one process and its database pool.
- **Docs.** A captures and jobs section in `apps/docs/docs/developer-guide/world-api.md`, and `docs/adr/0004-…`.
- **Cost.** Model spend per page is bounded by the image (about 1.6k input tokens at the default size) and the text read. The ledger records the actual figures, and verification records a three-page letter's cost. The worker polls an indexed table every two seconds, so database load is negligible.

## Non-goals

- Audio, transcription of recordings and resumable uploads (`recording-to-story`). Bulk photo intake, photo descriptions and photo questions (`photo-intake`).
- PDFs and multi-page files. Each page is one image. A media `range` pointing at one page of a larger file stays unused here.
- Splitting one capture into several stories, and merging a capture into an existing story.
- Translation. The text keeps the page's language, which is recorded.
- Enforcing an allowance, member keys, or showing members their usage (`ai-usage-allowance`, `member-ai-keys`).
- Moving existing `BackgroundTasks` work (indexing, change summaries) onto the jobs table. It is possible later and is not needed here.
- A World event kind for capture progress. A capture is private to its member, and clients poll it.
- HEIC input. Phone browsers hand over JPEG from the camera and photo picker. HEIC decoding can follow if verification shows it is needed.

## Open Questions

Each needs an owner decision before apply. Options are detailed in design.md.

**Decision (2026-12-06, owner):** the recommended option is approved for all nine questions. tasks.md and design.md are written against them.

1. **What does the draft's body start as?** (design D3) (a) The raw reading, line breaks as on the page. (b) The reading lightly tidied by rule: wrapped lines joined, paragraphs and `[unclear]` marks kept, hyphenated line ends rejoined, no rewording. (c) A second model pass that also fixes punctuation and spelling. (d) A story written up by the model from the reading. Recommendation: **(b)**. It cannot say anything the page does not, it keeps the writer's spelling and voice, and it costs no second call. Shaping it further is what Evolve is for.
2. **Who can read derived text?** (design D5) (a) Whoever can read the source, under `can_read_media`. (b) The source's owner only. Recommendation: **(a)**, as design.md leans. A reader who can see the page can read it anyway.
3. **What does "no provider configured" mean?** (design D6) (a) A setting, `PAGE_READING_ENABLED`, plus a check that the configured provider accepts images. When either fails, jobs wait and resume on their own once reading is available. (b) A new `AI_LLM_PROVIDER=none` value that every AI path must handle. Recommendation: **(a)**. It is narrow, and the allowance change can reuse the same waiting state.
4. **Where does the jobs worker run?** (design D2) (a) A loop inside core-api, started in the lifespan. (b) A separate ECS service on the same image. Recommendation: **(a)**, as design.md leans. Page reading waits on the provider rather than computing. One process, two jobs at a time and a lease make it safe. (b) stays open by running the same worker entry point as its own command.
5. **Who is the teller of a captured page?** (design D9) Only if `story-told-by` has shipped. (a) Ask "Who wrote this?", defaulting to the legacy's subject, with "Me" and "Someone else" as choices. (b) Always the subject. (c) Leave it empty, so the author is the teller. Recommendation: **(a)**. Letters from the subject are the common case, but letters to the subject are common too.
6. **Do existing model calls write ledger rows in this change?** (design D8) (a) Yes, in a separate final PR group. Adapters report usage to a per-call scope, and each call site opens one. (b) No. Only derivations write rows now, and the rest join with `ai-usage-allowance`. Recommendation: **(a)**. design.md asks for every call from the first job, a month of real figures is what sizing an allowance needs, and the group can slip without blocking the capture loop.
7. **How does the edit page show the source?** (design D10) (a) A sources panel on the edit page: side by side and resizable on wide screens, folded above the text on narrow ones, shown only when the story has `source` attachments. (b) A separate review page before the edit page. (c) The page image above the text in the single column. Recommendation: **(a)**. The member reads and corrects with the page in view, and the same panel serves recordings later.
8. **How is the order change recorded?** (design D11) (a) A short new ADR 0004 covering the order after the question engine and the jobs worker's placement. (b) Amend ADR 0003's follow-on list. (c) Leave it to design.md. Recommendation: **(a)**, as design.md suggests, written in this change's first PR.
9. **Where does "Add a letter or page" appear?** (design D10) (a) The legacy page only, as a second item under "Add Story". (b) Also on Overview. (c) Also on question cards. Recommendation: **(a)**. A page belongs to one legacy, and the legacy page is where members add to it. Question cards get "Say it out loud" in `recording-to-story` and photo questions in `photo-intake`.
