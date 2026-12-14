# Phase 1 (Capture): Planning Frame

Dec 5, 2026 · @Joe Hewitt

**Status:** planning frame for five drafted capture changes, a follow-on to photo intake (proposed, implementation on hold) and a proposed change for export and departure. Attachment and teller decisions were recorded on 2026-12-05. The remaining changes have their own approval gates. Each change's proposal and design record the owner's decisions.

Read with [design.md](design.md) (the direction), the [brief](../2026-10-platform-direction/brief.md) and [ADR 0003](../../adr/0003-postgres-knowledge-store.md).

## Order and dependencies

```
 story-attachments ──┬──▶ page-to-story ──┬──▶ recording-to-story
   (A, no AI)        │     (C: jobs,      │     (D: audio, resumable
                     │      derived text, │      upload, transcription)
                     │      ledger)       │
                     │                    └──▶ photo-intake
                     └───────────────────────▶  (E: bulk, EXIF,
 story-told-by ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─▶   photo questions)
   (B, parallel with A; C, D, E preset the teller when B has shipped)
 E ──▶ story-photo-gallery-and-details
        (E2, proposed, on hold: add to gallery, details from a story)
 A, B and C ─────────▶ export-archive (F: offline copy and departure)
```

| Change | Hard dependencies | Soft dependencies | Can run beside |
| --- | --- | --- | --- |
| `story-attachments` (A) | none | none | B |
| `story-told-by` (B) | none | none | A, C |
| `page-to-story` (C) | A | B (teller preset) | B |
| `recording-to-story` (D) | A, C | B | E |
| `photo-intake` (E) | A; C's jobs and derived text for descriptions | B; question engine (shipped) | D |
| `story-photo-gallery-and-details` (E2) | E merged to `develop`; E's verification (14.x) should finish before E2 starts | none | F |
| `export-archive` (F, working name) | A's media access and cleanup records, B's person rules, C's worker and derived text | D and E extend archive and withdrawal coverage when they add new data | D, E |

**E2 is pending.** `story-photo-gallery-and-details` was proposed on 2026-12-13 after the first look at E on staging: a photo added in the story editor never reaches the gallery, so it never gets E's details, description or photo questions. It adds an owner-only "Add to gallery" and "Remove from gallery", makes the story's photo viewer open the shared details, and makes descriptions of a photo in no gallery owner-only. The owner approved its proposal and then put implementation on hold. Its artifacts are in `openspec/changes/story-photo-gallery-and-details/`. It is not part of the Phase 1 launch scope unless the owner says so.

A, B and C together deliver the private letter-to-draft flow for evaluation. F is part of the Phase 1 launch scope. A's interim export links require a live account. F delivers the offline copy a departing member can keep.

**Migrations across parallel branches.** Alembic revisions chain in merge order. A branch that merges second re-points its first revision's `down_revision` to the new head before merge and re-runs the upgrade/downgrade check.

## Shared names

Each name is owned by one change. Later changes extend, never redefine.

| Name | Owner | Shape (draft; the owning design may refine) |
| --- | --- | --- |
| `story_attachments` | A | `story_id` (cascade), `media_id` (cascade), `role` (`source` \| `illustration`), `position`, `range` JSONB nullable (`{start_ms, end_ms}` or `{page}`), `added_by`, `created_at`; unique `(story_id, media_id)` |
| Media read rule | A | One function, `can_read_media(...)`, and one bulk criteria builder for lists, in a new `services/media_access.py`. Replaces `_check_media_access` and every inline media check. Principle 11 |
| Upload origin | A | Persist the uploader and originating legacy from upload start, including for private uploads. A checks origin on confirm. C and D validate the confirmed source against caller and origin before creating a capture. Gallery membership requires a separate sharing action. |
| World ref types `media`, `person` | A adds `media`, B adds `person` | Each extends the `world_changes.ref_type` check constraint in its own migration |
| Teller | B | `stories.teller_person_id` nullable, FK `persons` SET NULL. Empty means the author told it |
| Person records for people without accounts | B | `persons` gains `created_by_user_id` and `user_id` (unique, nullable: a user's own person, linked on first need). Principle 17 rules on listing and matching |
| `jobs` | C | `kind`, `status` (`queued` \| `running` \| `waiting` \| `succeeded` \| `failed` \| `cancelled`), `payload` JSONB, `attempts`, `max_attempts`, `run_after`, `locked_by`, `locked_at`, `last_error`, `user_id`, `legacy_id`, `dedupe_key` unique nullable, timestamps. Claimed with `FOR UPDATE SKIP LOCKED` by a loop started in the `main.py` lifespan; a lease timeout makes a crashed claim claimable again |
| Job handler registry | C | Handlers registered by `kind`. C registers `page.read`. D registers `audio.transcribe`. E registers `photo.describe` |
| `derived_texts` | C | `media_id` (cascade), `kind` (`transcription` \| `transcript` \| `description`), `language`, `provider`, `model`, `text`, `segments` JSONB nullable, `job_id`, `created_at`. Readable by whoever can read the media |
| `captures` | C | One row per member capture action: `legacy_id`, `user_id`, `kind` (`page` \| `recording`), `status`, the job, the draft `story_id` once made. Pages are linked through `capture_media` (capture, media, position). The thing a client polls. Photo stories start from the edit page and make no capture |
| `ai_usage_events` (the ledger) | C | `user_id`, `legacy_id` nullable, `operation`, `provider`, `model`, `input_tokens`, `output_tokens`, `audio_seconds`, `images`, `key_source` (`instance` for now), `job_id` nullable, `created_at`. Written, never enforced, in Phase 1 |
| Non-streaming model call with usage | C | A `generate(...)` on the LLM provider protocol that accepts text and image content blocks and returns text plus usage. Streaming callers are unchanged |
| `StorageAdapter` reads | C | `read_bytes(path, max_bytes)`. D adds multipart upload methods |
| Transcription adapter | D | `TranscriptionProvider` protocol with `none` default. Hosted and self-hosted implementations; the adapter owns splitting long files |
| `media.confirmed_at` | A | Null until confirmed; backfilled to `created_at`. Lists, snapshot, export and attaching require it for anyone but the owner |
| Job priority, per-kind concurrency, reschedule, periodic jobs, retry | C | Asked for by D and E; defined once in C so later changes only register kinds |
| `derived_texts.requested_by_user_id`, `listDerivedTexts` | C | E's requester can remove a description; D's player and E read derived text through it |
| Draft step | C | `make_draft(..., tidy=strategy, question_id=...)`. Pages tidy by rule; D supplies a model tidy for speech |
| `media_uploads`, `media.consent` | D | Multipart state; consent kept with the source, which outlives its capture |
| `story_teller_declines`, teller confirmation | B | A named member's "remove my name" sticks; naming someone without an account asks for a confirmation that D's recording consent also satisfies |
| `media.sweep_unfinished` | D | Periodic job on C's worker; also clears A's unconfirmed uploads |
| Inline images as `illustration` attachments | E | Backfill and on-save sync, so photos used inline do not read as untold |
| Gallery membership (`addMediaToGallery`, `removeMediaFromGallery`, `getMedia.gallery`) | E2 (pending) | Owner-only add and remove of a photo from a legacy's gallery, with removal dropping other members' attachments that depended on it. Extends E's gallery rule, changes none of it |

**Capture contract.** Principle 18 puts capture in the World API. A owns media upload and attachment operations under `/api/world/v1/legacies/{legacy_id}/...`. C owns `captures` (create, read) there. Only the member who started a capture can poll its status, including after sharing the resulting story. New web surfaces for attaching and capturing go through the World SDK. The existing `/api/media` routes keep serving the gallery.

**Draft creation.** A capture makes its draft on the server, as an author-only `draft` with the source attached. This differs from the edit page's create-on-first-input rule, which stays for stories typed by hand. `story-authoring` gains a requirement for it in C.

## Findings each change must carry

From reading the code at `ecfd640`. Each is assigned to one change.

| Finding | Where | Change |
| --- | --- | --- |
| Any non-pending member of an associated legacy can open any media. Principle 11 and design risk 2 | `services/media.py:863` | A |
| `scalar_one_or_none` on legacy membership raises when a user belongs to two or more associated legacies | `services/media.py:130, 863-918, 1064` | A |
| Confirm does not compare stored size to declared size, against `media-upload-integrity` | `services/media.py:199` | A |
| Account deletion leaves the user's S3 objects behind; legacy deletion leaves user-owned media rows | `services/settings.py:432`, `services/legacy.py:1052` | A |
| No media in the snapshot, export without files, no media in the tripwire | `services/world_snapshot.py`, `services/settings.py:763`, `tests/world_tripwire.py` | A |
| Deleting the creator's account cascades to the legacy itself. Other contributors can lose their shared space | `models/legacy.py:53`, `services/settings.py:509` | F |
| Even a 304 response builds and hashes the viewer's full World view. Adding media increases work with gallery size | `services/world_snapshot.py:538` | A measures gallery reads, C measures mixed load, E repeats with bulk intake |
| `GET /api/persons/match-candidates` searches every person in the instance for any signed-in user. With people who never signed up that becomes the directory principle 17 forbids | `routes/person.py:19`, `services/person.py:56` | B |
| Seven story-card components show the author separately. "Told by" needs one shared byline component | `StoryCard`, `StoryCardList`, `RecentStoriesList`, `RecentlyViewedSection`, `StoryViewHeader` | B |
| Providers only stream text; usage metadata never reaches callers; only Bedrock output tokens are counted; `token_count` is never filled | `adapters/ai.py:42`, `adapters/bedrock.py:155, 320`, `routes/ai.py:928` | C |
| No background job store; `BackgroundTasks` work is lost on deploy | `routes/story.py:95`, `services/story_version.py:787` | C (worker); moving existing tasks is out of scope |
| The storage adapter cannot read object bytes; no image library (Pillow) for resizing to model limits | `adapters/storage.py`, `pyproject.toml` | C |
| core-api is one uvicorn process on 512 CPU / 1 GiB; the database pool is the SQLAlchemy default (5 + 10) | `infra/cdk/lib/ecs-env-stack.ts:223`, `app/database.py:69` | C |
| The edit page is a single `max-w-3xl` column; a source shown beside the text needs a layout | `StoryEditPage.tsx`; `EvolveWorkspace.tsx` has the resizable-panel precedent | C |
| Bedrock IAM allows only Anthropic models and Titan embeddings; no `transcribe:*`. The catalog lists `voxtral-small-24b` and `voxtral-mini-3b`, Bedrock models whose audio support must be confirmed | `infra/cdk/lib/constructs/core-api-permissions.ts:36`, `config/bedrock_models.yaml:29` | D |
| No `media-src` in the CSP (production in `apps/web/nginx.conf`, three copies; dev in `vite.config.ts`); no Permissions-Policy | `apps/web/nginx.conf` | D |
| Single presigned PUT, 10 MB cap hard-coded, no multipart, no abort-incomplete-multipart lifecycle rule on the bucket | `config/settings.py:118`, `infra/cdk/lib/mosaic-life-stack.ts:322` | D |
| No audio, `MediaRecorder` or `getUserMedia` anywhere in the web app | `apps/web/src` | D |
| Every uploader takes one file; no byte progress (fetch, not XHR); no EXIF reading on either side | `features/media/` | E |
| No `<Toaster>` is mounted; components use inline `role="status"` text | `components/ui/sonner.tsx` | any change that needs a notice uses inline status, as today |

## Decisions to carry into the OpenSpec changes

| Change | Required revision before implementation |
| --- | --- |
| A · Attachments | Align upload origin and gallery sharing with C. Show a gallery photo's existing audience beside it in a private story. At share time name every audience with access, including linked legacies. Defer public publishing for new captures. Deny fresh reads immediately on withdrawal and cap issued media download URLs at five minutes. Persist pending file deletions before removing their database references so cleanup survives a crash. |
| B · Tellers | Restrict private subject matching to existing grants unless the family explicitly opts in. Provide a discoverable request path for a named person without an account, with private identity verification and review of material involving other contributors. Show how byline removal differs from redacting words or withdrawing a source. |
| C · Pages | Accept a private upload from the caller and originating legacy before a story exists. Keep the letter, transcription and draft private through retries and manual drafting. Show “Only you can see this” on the new draft. A worker finishing after withdrawal must discard its result. |
| D · Recordings | Explain keeping the recording, provider transcription and subsequent sharing. Agree on the confirmation wording and connect it to B's request path. Preview the full recording and transcript audience. A playback range may guide listening, but only a separately deliverable excerpt can be offered as excerpt-only sharing. |
| E · Photos | Distinguish adding photos to the legacy gallery from privately capturing a page. Apply access rules to thumbnails, descriptions, location suggestions and photo questions. Identify the file the owner takes home if location metadata was stripped. Page large galleries using authorization filters before counts and page boundaries. |
| F · Export and departure | Offer “Download my contributions” and “Remove my contributions” in Settings. Package the member's readable stories, retained source files, transcripts and attachment relationships with an offline index and machine-readable manifest. Scope the archive to the member's own contributions. Define management handover and the no-successor outcome. Retry pending cleanup on C's worker and verify removal from live reads, derived data and storage. Document retention and restore behavior for versions, backups, provider copies and temporary archives. |

## Phase 1 launch verification

- **Private capture and revocation (A, C, extended by D and E).** In Compose, upload a letter as one member and use a second member of the same legacy to check the gallery, file URL, search and World sync during upload, processing and draft review. Share it, confirm the intended reader can open it, then revoke the grant. Verify subsequent reads, AI context and sync reflect the change, and check an already issued download link against its five-minute expiry. Repeat with a linked-legacy reader and a viewer outside both legacies.
- **Taking contributions home (B, C, F).** Use a shared legacy with two contributors. Download the creator's archive, complete handover and delete the creator's account. Open the story, letter and transcript offline. Verify the second contributor can still open their own work in the legacy. Exercise the agreed no-successor path, retry a failed storage deletion, and check that a late job cannot recreate withdrawn content.
- **Usability (C, F).** Ask someone who rarely uses a computer to save a letter privately, say who can see it, share it with the intended family, withdraw it and find their offline copy. Record where they needed help and verify their audience prediction from the reader's account.
- **Capacity (A, C, D, E).** Agree workload sizes and targets before testing. Compare normal reading with a large active gallery, a reader belonging to many legacies, and simultaneous bulk photo intake and audio capture. Record p95 read latency, oldest waiting capture, peak task memory and database connections. Use the results to decide whether jobs need their own ECS task before wider rollout.

## Overlapping spec deltas

Several changes modify the same living spec. The change that archives second rebases its delta on the living text the first one left.

| Living spec | Changed by |
| --- | --- |
| `world-snapshot` | A (media, attachments), B (tellers) |
| `media-upload-integrity` | A (declared-size check, confirmation), D (multipart, audio). D's text already includes A's fix |
| `story-authoring` | A, B, C, E |
| `story-reading` | A, B |
| `world-questions`, `question-cards` | D ("Say it out loud"), E (photo questions). E's text already includes D's |
| `story-attachments`, `media-access` | A, E (another member's gallery photo may be attached as an illustration, granting nothing; images held back until prepared) |
| `recording-capture` | D, E (a recording capture can name photos for its draft) |
| `photo-intake` (new in E, not yet archived) | E2 states its rule for describing a photo in no gallery as a requirement in its own `story-photo-details`. Fold the overlap when E archives |
| `world_changes.ref_type` constraint (migration, not spec) | A adds `media`, B adds `person`; the second to merge lists both |

## Task routing

Every task in these changes carries a routing tag right after its number, so `/opsx:apply` can hand it to an agent of the right capability. The convention is in [SPEC-DRIVEN-WORKFLOW.md](../../developer/SPEC-DRIVEN-WORKFLOW.md#task-routing).

## Planning checklist per change

1. Confirm the design's "Current state" rows that the change touches against the code, and correct them in the proposal.
2. Answer each open decision from design.md that the change touches, with options and a recommendation.
3. State the web app changes.
4. Carry the applicable [design principles and phase-planning checks](design.md#planning-a-phase) into the spec deltas, including ownership, audience, withdrawal, offline export and scale.
5. Write tasks with routing tags, dependencies between task groups, and a final verification group covering the assigned launch scenarios above.
6. Run `openspec validate <change> --strict`.
