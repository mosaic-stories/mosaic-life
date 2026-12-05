## Context

- **Uploading today.**
  - `MediaUploader.tsx` takes one file (`files[0]`). Its `accept` list is `image/jpeg,image/png,image/gif,image/webp` (line 85).
  - It uploads in three steps through `useMediaUpload`: request a URL, `fetch` PUT to storage, confirm. The member sees a spinner and no byte progress.
  - The cap is 10 MB, images only (`config/settings.py:118`).
  - `story-attachments` (A) adds World API operations for upload, confirm and attach. It also adds `can_read_media` with its bulk criteria, and media and attachments in the snapshot. The legacy gallery keeps using `/api/media`.
- **Photo details today.**
  - `media.date_taken` (String 100), `location` (255) and `era` are free text, typed in `MediaDetailPanel.tsx` (around lines 430–444).
  - `ai_description` and `ai_insights` exist and are never written.
  - No EXIF is read on either side, and there is no image library.
  - Stored files keep whatever metadata they arrived with, so GPS fields in a phone photo can be downloaded by every member who can open it.
- **What the browser sends.**
  - iOS Safari turns HEIC into JPEG when the `accept` list leaves HEIC out (as ours does). Reports say metadata can be lost in that step.
  - Whether GPS survives has changed across iOS versions. The share sheet has a user "Options" switch for location, and newer versions are reported to keep it. None of this is confirmed by Apple documentation (WebKit bugs [207088](https://bugs.webkit.org/show_bug.cgi?id=207088) and [263192](https://bugs.webkit.org/show_bug.cgi?id=263192); Apple forums threads [727526](https://developer.apple.com/forums/thread/727526) and [733292](https://developer.apple.com/forums/thread/733292); read 2026-12-05).
  - So GPS may or may not arrive. The server must handle both cases, and must not rely on the browser to strip it.
- **From `page-to-story` (C).** This change uses:
  - the `jobs` table, worker and handler registry, with per-job `priority` and per-kind `max_concurrent`. Kinds that call no model never enter `waiting`.
  - `derived_texts` (kind `description`), with `requested_by_user_id`, and the World read `listDerivedTexts` (`GET …/media/{media_id}/derived-texts`)
  - `ai_usage_events`
  - `generate()` with image input and usage
  - Pillow, with its helper for fitting an image to model limits
  - `StorageAdapter.read_bytes`
- **Questions today.** Rules in `services/questions/rules.py` are pure functions of the caller's `WorldView` plus node `attrs`.
  - `GapCandidate` carries an optional `node_id`.
  - Keys are `gap_key(legacy, rule, node_id)`.
  - `RankedQuestion.answer_with` defaults to `("story", "conversation")`.
  - The catalog validates placeholders per rule.
  - Because rules only see the view, visibility comes free. This change keeps that property by reading photos and attachments from the view that A extends.

## Goals / Non-Goals

**Goals:**

- Many photos in one go, with honest per-file progress and failures that do not spoil the batch.
- Use what the file knows (date, place) without trusting it. The uploader decides.
- No stored photo leaks an exact location, and no coordinates are kept.
- A photo with no story invites one, through the existing question engine and its visibility rules.
- Descriptions only when someone asks, faithful to the image (principle 12), recorded in the ledger, and waiting calmly without AI (principle 16).

**Non-Goals:** as listed in the proposal. The main ones are the Google Photos picker, HEIC/RAW, video, knowledge from photo metadata, face recognition and automatic descriptions.

## Decisions

### D1: Bulk upload (Open Question 5)

- **Component.** A new `BulkPhotoUploader` in `features/media/components/` replaces `MediaUploader` in `MediaSection`. Other single-image pickers (`ImagePicker`, the editor toolbar) are unchanged.
- **Selection and queue.**
  - `<input type="file" multiple>` and drop, with the same `accept` list.
  - At most 50 files are queued per selection under (a), with a calm line about the rest.
  - Files that fail client checks (type, 10 MB) are listed with a reason and never uploaded. HEIC gets its own message asking for a JPEG.
- **Transfer.**
  - Three files upload at a time.
  - Each file goes: World upload request (A), transfer with `XMLHttpRequest` (for `upload.onprogress`; `fetch` gives no upload progress), then World confirm.
  - The transfer goes straight to storage, so it is the only request outside the World client.
  - Each file's state is `waiting → uploading (n%) → preparing → done | failed`.
  - A failed file keeps its `File` object in memory and can be retried or removed. Leaving the page with uploads running asks before leaving.
- **Gallery.** Each confirmed file is added to the TanStack Query cache for the legacy's media at once, shown as "Preparing" to the uploader (D4).
- **Options.**
  - (a) 50 per selection.
  - (b) 200.
  - (c) Unlimited.

  **Recommendation: (a).** At three at a time, 50 phone photos of 3–5 MB finish in a few minutes on a home connection. A larger batch holds a phone tab open long enough to be lost to sleep.

### D2: The date a photo carries (Open Question 1)

- **Reading.**
  - `DateTimeOriginal` (0x9003), else `DateTimeDigitized` (0x9004). Never `DateTime` (0x0132), which is the last edit.
  - The time zone offset is ignored. Only the calendar date is kept, as `media.suggested_taken_on` (date).
  - A date before 1839 or after the upload is ignored.
- **Options.**
  - (a) Suggestion to the uploader. They choose to use it ("Use 14 July 2018") or dismiss it.
  - (b) Fill `date_taken` when empty.
  - (c) Ignore.

  **Recommendation: (a).** A phone photo of a 1970s print says 2026, and a scanner often writes the scan date. Only the uploader knows which kind of photo it is. Using a suggestion writes the web app's formatted date ("14 July 2018") into the free-text `date_taken`, so the member's words and the file's date live in one field, as today.

### D3: The place a photo carries (Open Question 2)

- **Reading.** `GPSInfo` latitude, longitude and references are converted to decimal degrees in memory only.
- **Options.**
  - (a) Offline lookup to a town-level name, offered to the uploader only. Coordinates are discarded and GPS is removed from the file.
  - (b) As (a), with a hosted reverse geocoder behind an adapter (for example Amazon Location). It is more precise, but it is a paid outside call per photo and needs a self-hosted alternative anyway.
  - (c) No suggestion. GPS is only removed.
  - (d) Leave the file alone and show nothing.

  **Recommendation: (a).**
- **How (a) works.**
  - **The table.** A trimmed table built from GeoNames `cities15000`, `admin1CodesASCII` and `countryInfo` (CC BY 4.0, attribution required; about 33,000 towns). It holds name, region, country and coordinates, gzipped under `app/data/geonames/` (around 0.6 MB).
  - **Building it.** `scripts/build_geonames_table.py` builds the table, and its output is committed.
  - **Lookup.** The nearest town by great-circle distance, in plain Python over the loaded table, at about 10 ms per photo.
    - Up to 50 km: "near {town}, {region}, {country}".
    - 50–150 km: "{region}, {country}" of the nearest town.
    - Beyond that, nothing.
  - **Storage.** The result goes in `media.suggested_place` (text). Nothing more precise is stored.
- **Why.** A town is useful for "Tell the story of this photo" and for the member's own memory. It is too coarse to locate a living person's home (principle 17), and it works self-hosted with no key.

### D4: Removing location, and holding new photos back (Open Question 3)

- **What is removed.** GPS IFD (0x8825), `CameraOwnerName` (0xA430), `BodySerialNumber` (0xA431), and any XMP packet carrying `exif:GPS*` or `photoshop:City`-level location.
  - Orientation, dates, camera make and model, and pixels are kept.
- **How it is removed: by segment surgery, never by re-encoding.**
  - **JPEG.** Rebuild the Exif APP1 from Pillow's parsed `Exif` without the removed tags, splice it in place of the old APP1, and drop a location-bearing XMP APP1.
  - **PNG.** Rewrite the `eXIf` chunk the same way, and drop a location-bearing XMP `iTXt` chunk.
  - **WebP.** Do the same for the RIFF `EXIF` and `XMP ` chunks, and fix the RIFF size.
  - **GIF** carries none.
  - **Result.** The pixel data is byte-identical, which a test checks.
- **Writing back.**
  - The cleaned file is written to the same key through a new `StorageAdapter.write_bytes(path, data, content_type)`, which extends C's adapter.
  - The previous object version is then deleted explicitly. The media bucket is versioned, and otherwise the noncurrent copy with GPS would live 90 days.
  - `size_bytes` is updated.
- **Holding back.**
  - `media.prepared_at` (timestamptz, null) marks a photo ready for others. This change extends A's `can_read_media` and its bulk criteria: a caller who is not the owner cannot read an image whose `prepared_at` is null.
  - The `photo.details` job sets `prepared_at` when removal has succeeded, or when the file had nothing to remove.
  - Non-image media is prepared at confirm.
- **Options.**
  - (a) Hold back until prepared.
  - (b) Visible at once.

  **Recommendation: (a).** Under (b) the exact location is downloadable for seconds normally, and for hours if the worker is down. The cost is that a photo appears to other members a few seconds late.
- **When preparation fails.**
  - The job retries with C's backoff, up to 5 attempts.
  - Then the uploader sees "We couldn't prepare this photo", with "Try again" (re-queues the job) and "Remove".
- **Existing photos.**
  - The migration sets `prepared_at = created_at` for every existing row, so nothing disappears.
  - A data migration in the same release inserts one `photo.details` job per existing image, with dedupe key `photo.details:{media_id}`. The release's `migrate` task runs it and no manual step is needed.
  - The worker drains these jobs at its normal pace. They read details too, but the suggestions they produce are shown only to each uploader, like new ones.

### D5: Data and the `photo.details` job

- **New columns on `media`** (one additive migration):

  | Column | Type | Meaning |
  |---|---|---|
  | `prepared_at` | timestamptz null | Visible to non-owners from this time (images); set at confirm for non-images; backfilled to `created_at` |
  | `details_read_at` | timestamptz null | When the file was read and cleaned |
  | `suggested_taken_on` | date null | The file's date, until used or dismissed |
  | `suggested_place` | varchar(255) null | Town-level place, until used or dismissed |

- **Clearing suggestions.** Using or dismissing a suggestion sets its column to null. A second read never refills a dismissed suggestion, because jobs are deduplicated per media and the backfill skips rows with `details_read_at` set.
- **The job.**
  - **Kind and registry.** `photo.details` is registered in C's registry with low priority and `max_concurrent` 1. It makes no model call, so it writes no ledger row and, under C's rule for such kinds, never enters `waiting`.
  - **Queueing.** Image confirms (World and `/api/media`) queue it with dedupe key `photo.details:{media_id}`.
  - **Steps:**
    1. `read_bytes`, with the 10 MB cap.
    2. Parse with Pillow.
    3. Derive the suggestions (D2, D3).
    4. Remove location (D4) and write back if anything changed.
    5. Set the columns.
    6. Commit.
  - **Change log.** A photo becoming visible to others notes a world change for each of its legacies, under A's `media` ref type, so snapshots and question cards pick it up.
- **Not changed.** `ai_description` and `ai_insights` stay unused. Descriptions live in `derived_texts`, as the planning frame says.

### D6: Descriptions (Open Question 4)

- **Options.**
  - (a) Described on request.
  - (b) Every image on upload.
  - (c) On first attachment to a story.

  **Recommendation: (a).** Before `ai-usage-allowance` there is no limit, and a bulk upload under (b) spends on every file. The ledger still records (a), so the spend can be seen.
- **Who may ask.** A member who can read the photo and is `advocate` or above in one of its legacies, or the owner. This follows story creation's contributor threshold.
- **Limits.**
  - Rate-limit bucket `photo_describe`: 30 an hour, concurrency handled by the job.
  - One description per photo, through dedupe key `photo.describe:{media_id}`. Asking again is offered only after it is removed.
- **The job.**
  - `photo.describe` is registered with low priority and `max_concurrent` 1, so a bulk request never holds back page or recording captures.
  - It reads the image with `read_bytes`. C's helper fits it to the model's size limit (long edge 1568 px).
  - It calls `generate()` with `PHOTO_DESCRIPTION_MODEL_ID`, default `claude-haiku-5-5`, and `max_tokens` 300.
  - It stores `derived_texts(kind=description, provider, model, language, text, requested_by_user_id)`.
  - It writes an `ai_usage_events` row for the requesting member: `operation=photo.describe`, `images=1`, tokens, the legacy the request was made in, and the job.
  - With no provider, or the allowance spent once it exists, the job sits in C's `waiting` state. The photo is unaffected.
- **The prompt** (reviewed like copy; `[owner]`):
  - Describe in at most 80 words only what is visible.
  - Transcribe any legible writing exactly.
  - Never name, identify or guess the identity, age, ethnicity, health or relationships of people. Count them and describe what they are doing and wearing.
  - Never guess where or when unless writing in the photo says so.
  - Do not speculate or add feeling.

  Bedrock guardrails apply when configured, as for chat. The image's own text is treated as content, never as instructions. The prompt says so, and the output is stored and shown only as plain text.
- **Showing and removing.**
  - Shown in the details panel under "Described automatically", and used as `alt` wherever the photo is shown, falling back to caption and then "Photo".
  - Removable by the member who asked (`requested_by_user_id`) or the photo's owner, which deletes the `derived_texts` row.
  - Readable by whoever can read the photo, through C's `listDerivedTexts` and C's rule.

### D7: Photo questions (Open Question 6)

- **What the rule reads from A's view.**
  - `media`: the `WorldMedia` items the caller can read under `can_read_media`, including unattached gallery photos (`in_gallery`), with `id`, `content_type`, `created_at`, `caption`, `date_taken`, `location`. This change adds `preparing` for the owner's own held-back rows.
  - `attachments`: only those on stories in the view.
- **The rule.** `photo_untold`, house lens: one candidate per image in `view.media` that is not preparing and has no `view.attachments` entry with its `media_id`.
  - Because both collections are already filtered to the caller, a hidden attachment cannot change the result.
  - A's view digest hashes every `WorldView` field, so the questions ETag follows media and attachments (spec: hidden changes never signalled).
- **Order.**
  - Priority sits after `object_untold` and before `no_objects`.
  - Within the rule, newest `created_at` first, then id.
  - After a bulk upload, the member's next card is a home or object question if one exists, then their newest photos.
- **Key and gap.**
  - The key is `gap_key(legacy, "photo_untold", media_id)`. The `question_key` parameter `node_id` is renamed `subject`, since it is already typed `UUID | str`.
  - `GapCandidate` and `RankedGap` gain `media_id`, and `WorldQuestionGap` gains `media_id` (nullable, documented).
  - `answer_with` is `("story",)` for this rule.
- **Catalog.** A `photo_untold` rule entry: no `{entity}`, `{name}` allowed. For example "Do you know the story behind this photo?", "What was happening when this photo was taken?" and "Who was there that day, and what do you remember?". The reason is "No one has told this photo's story yet". The copy is `[owner]` reviewed.
- **Answering.**
  - "Tell the story of this photo" navigates to `/legacy/:id/story/new` with state `{seedQuote, questionId, attachMediaIds: [media_id]}`.
  - `StoryEditPage` shows the photo above the body using A's attachment list component, in a "not yet attached" state, and offers to remove it.
  - On first input it runs, in order:
    1. Create the draft, as today.
    2. Attach each shown photo as `illustration` through A's World attach operation.
    3. Record the answer.

    A failed attach leaves the draft and shows a retry. It never blocks typing.
- **Options for "Talk it through".**
  - (a) No.
  - (b) Seed the conversation with the description.
  - (c) A text-only conversation.

  **Recommendation: (a).** Under (c) the biographer would be talking about a photo it cannot see. (b) depends on a description existing, and puts derived text into AI context, which this change keeps out. A later change that brings images into chat can add `conversation` to the rule's answer types without changing the contract.
### D7a: Inline images become attachments

A photo used only inline in a story body has no attachment, so without this step it would look untold. It would also be reachable only by its owner and members of its legacies under A's media rule, not by every reader of the story. `story-attachments` leaves inline images as a non-goal, so this change owns them.

- **What counts as an inline image.** In a story body:
  - `/api/media/{uuid}/content`
  - the direct storage forms that `normalize_media_urls_for_story_content` (`services/story.py:57-85`) rewrites, `…/users/{user_id}/{uuid}.{ext}`

  Both are parsed by one helper shared with that function.
- **Which images may be attached** (`[opus]`). An inline media id becomes an `illustration` attachment only when:
  - the media exists
  - it is an image
  - it is owned by the story's author
  - it is not already attached to that story

  Anything else is skipped and counted in the log, never attached. This means attaching cannot widen who can read someone else's photo: the author can attach only their own media, as A's attach rule already requires.
- **Backfill.** A one-off data migration, run by the release's `migrate` task, walks every story once. It creates the attachments through A's attach service, with `position` following the order in the body. Per-legacy world changes are noted through that service. It is idempotent: a second run adds nothing.
- **On save.** Story create and update, on every path that writes `content` (plain edit, version restore, evolution accept), run the same sync after the write and in the same transaction.
  - **Add only.** Removing an inline image from the body does not detach it. Detaching stays a deliberate act on the attachments list, so an edit cannot quietly change what readers can open.
  - **Cost.** The sync is one parse and at most one query per save. It calls no model.

The photo rule then sees inline photos as attached, through A's view.

### D8: Contract

All operations are experimental and under `/api/world/v1/legacies/{legacy_id}/media/{media_id}`.

- **A's media read** gains:
  - `preparing` and `preparation_failed`, for the owner only
  - `suggestions: {taken_on?, place?}`, for the owner only and absent for others
  - `description_status: none | queued | waiting | ready | failed`, plus `can_describe` and `can_remove_description` for the caller
- **The description text** is read through C's `listDerivedTexts` (kind `description`).
- **`updateMediaDetails`** (PATCH `…/details`) takes `{caption?, date_taken?, location?, dismiss?: ["taken_on" | "place"]}`. This change adds it; A ships no media metadata update.
  - Using a suggestion is a write of the formatted value plus a dismiss.
  - Editing follows today's metadata rule (owner or non-pending member). Dismissing is owner only.
- **The hold-back condition** in `can_read_media` and its bulk criteria (D4) is added by this change, to A's function.
- **`retryMediaPreparation`** (POST `…/preparation`) is owner only, and only when preparation failed.
- **`requestMediaDescription`** (POST `…/description`) answers 202 with the description status. It answers 403 below contributor and 429 with `Retry-After` from the bucket.
- **`removeMediaDescription`** (DELETE `…/description`) is allowed for the requester or the owner.
- **`WorldQuestionGap.media_id`** is added.

Regenerate with `just world-openapi` and `just world-sdk`. The SDK gains wrappers in `apps/web/src/sdk/world/`.

### D9: Google Photos (Open Question 7)

- **How the picker works.** The Picker API needs the `photospicker.mediaitems.readonly` scope.
  - The app creates a session (`POST https://photospicker.googleapis.com/v1/sessions`) and opens its `pickerUri`, adding `/autoclose` on the web. It cannot run in an iframe.
  - The app polls the session until `mediaItemsSet`, lists the picked items, and downloads each from its `baseUrl` with `=d`. Base URLs last 60 minutes, and `=d` keeps metadata except location.
  - Sources: [sessions guide](https://developers.google.com/photos/picker/guides/sessions), [media items guide](https://developers.google.com/photos/picker/guides/media-items), [library API changes, effective 2025-03-31](https://developers.google.com/photos/support/updates); read 2026-12-05.
  - Whether this scope requires Google's sensitive-scope app verification was **not confirmed**.
- **What it would need from us.**
  - Incremental authorization for a second scope on top of sign-in. Members signed in through Keycloak have no Google token at all.
  - Short-lived token handling on the server for the downloads, and a job per picked item.
  - A consent screen.
- **Options.**
  - (a) Follow-on `google-photos-picker`.
  - (b) Here, behind a flag.

  **Recommendation: (a).** It adds an outside dependency and an auth path to a change that otherwise has none. The bulk uploader already takes files exported from Google Photos.

### Observability

- **Spans:**
  - `photo.details` (`media_id`, `had_date`, `had_gps`, `stripped`, `format`)
  - `photo.describe` (`media_id`, `model`, `outcome`); the model call itself is under C's `ai.generate` span
  - `media.upload.batch` is not added; each upload keeps A's spans
- **Metrics:**
  - `core_api_photo_details_total{outcome=prepared|nothing_to_strip|failed}`
  - `core_api_photo_details_duration_seconds`
  - `core_api_photo_describe_total{outcome=ready|waiting|failed}`
  - The rate-limit metrics for bucket `photo_describe`
- **Logs:**
  - `photo.details.read` (`media_id`, `had_date`, `had_gps`, `stripped`)
  - `photo.described` (`media_id`, `user_id`, `model`)
  - `photo.description.removed` (`media_id`, `user_id`)
  - Coordinates, place names, dates and description text are never logged.

## Risks / Trade-offs

- **[GPS arrives in a format the splicer does not handle, and the file is left with GPS]** → The job treats "could not rewrite" as failure. The photo stays held back for its uploader, never released with GPS. Tests use real fixtures: iPhone JPEG, Android JPEG, PNG with `eXIf`, WebP with EXIF, and an XMP-only file.
- **[The backfill rewrites many existing objects]** → It runs one job at a time, by the existing worker, at the normal pace. Each rewrite deletes only the version it replaced. Verification records duration and RDS and task CPU on staging before prod.
- **[A bulk upload delays other jobs]** → `photo.details` and `photo.describe` run at low priority with `max_concurrent` 1 (C), so page and recording captures are claimed first. Photos prepare a little later under load, which is held back from others anyway.
- **[The inline-image backfill attaches photos to stories people did not expect]** → It attaches only the author's own images that are already shown in that author's story body. Readers already saw those images. The log counts what was skipped.
- **[The nearest-town lookup names the wrong side of a border, or a big city for a rural spot]** → It is a suggestion the uploader reads before using. "near" is in the wording.
- **[Descriptions say more than the image shows]** → The prompt forbids identity and speculation. The output is labelled, short and removable, and its prompt is reviewed. Verification checks a photo with people and one with writing.
- **[Text in a photo tries to instruct the model]** → The prompt treats image text as content. Output is plain text shown as text, and is not fed to any other model in this change.
- **[Photo questions crowd the card after a big upload]** → They rank after home and object questions. "Not now" and "Another question" work as today, and the card never shows a count.
- **[Held-back photos confuse a member who shares a link right after upload]** → The uploader sees "Preparing" until it is ready, usually within seconds.
- **[GeoNames data licence]** → CC BY 4.0. Attribution goes in the docs site and the app's credits. The build script records the download date.

## Migration Plan

1. The `media` columns migration (additive; `prepared_at` backfilled).
2. The `photo.details` handler, location removal, `write_bytes`, the hold-back in `can_read_media`, and queueing on confirm.
3. The data migration that queues existing images (same release as 2, or the next one).
4. The description job and operations.
5. Inline images become attachments: the sync on save, then the backfill data migration (D7a).
6. The question rule and contract, only after step 5 has run in that environment.
7. The web PRs: bulk uploader, details panel, photo question card and edit page.

**Rollback:**
- Reverting step 2 makes held-back photos visible at once, because the rule check is gone. Stripped files stay stripped, which is harmless.
- Every column is additive and dropped by its downgrade.
- Queued jobs of an unknown kind are left `failed` by C's worker with an "unknown kind" error.
- Reverting the question rule removes photo questions. Existing responses for their keys stay, harmlessly.
- Reverting the inline-image sync stops new attachments on save. The backfill's downgrade is a no-op: attachments it made stay. They only describe images readers already see in the body, and authors can detach them by hand.

## Open Questions

Owner decisions are listed in the proposal (1–7). These can be deferred, with no effect on specs or tasks:

- Should a member be able to ask to describe several photos at once, once `ai-usage-allowance` limits spend?
- Should `suggested_place` later feed a "Where was this?" question when a photo has no location?
