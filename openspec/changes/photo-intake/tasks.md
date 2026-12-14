Each group below is one PR (< 400 LOC, not counting fixtures, the generated GeoNames table or regenerated contract files). Routing tags follow [Task routing](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md#task-routing). A (`story-attachments`), B (`story-told-by`), C (`page-to-story`) and D (`recording-to-story`) are all merged, so only dependencies within this change are listed. Items follow the owner decisions recorded in the proposal on 2026-12-13.

## 1. Media columns, town table and credits (PR 1)
Parallel with: 7, 10.

- [x] 1.1 [sonnet] Add `prepared_at`, `details_read_at`, `suggested_taken_on` and `suggested_place` to `Media`. Write the Alembic revision on head `c71e9a01ce14`, setting `prepared_at = created_at` for existing rows. Make `confirm_multipart` (`services/media.py`) set `prepared_at` for recordings. Verify with `alembic upgrade head`, `downgrade -1` and `upgrade head` on the compose database, then run `just validate-backend`
- [x] 1.2 [sonnet] Add `scripts/build_geonames_table.py`. It downloads `cities15000`, `admin1CodesASCII` and `countryInfo`, and writes `app/data/geonames/towns.tsv.gz` (name, region, country, lat, lon) with a header recording source, licence (CC BY 4.0) and date. Commit the output. Add `app/services/photos/places.py`: a cached loader plus `nearest_place(lat, lon)` applying the 50 km and 150 km bands in design D3. Verify with tests for a point in Dayton, a point at sea, a point 100 km from any town and a point near a border, then run `just validate-backend`
- [x] 1.3 [haiku] Add a "Credits" section to `apps/web/src/pages/About.tsx` and a new `apps/docs/docs/reference/credits.md` (linked in `mkdocs.yml`), both attributing GeoNames under CC BY 4.0. Verify that `just docs-build` and `just validate-frontend` succeed

## 2. Reading file details and removing location (PR 2)
Depends on: 1.

- [x] 2.1 [opus] Add `app/services/photos/metadata.py`. It reads the date (`DateTimeOriginal`, then `DateTimeDigitized`, ignoring out-of-range values) and decimal GPS from Pillow's `Exif`. Add `app/services/photos/strip.py` for segment-level removal of the GPS IFD, `CameraOwnerName`, `BodySerialNumber` and location-bearing XMP in JPEG APP1, PNG `eXIf`/`iTXt` and WebP RIFF chunks, with no re-encode. Add fixtures: iPhone JPEG, Android JPEG, PNG with `eXIf`, WebP with EXIF, an XMP-only JPEG, and a file with no metadata. Verify with tests that:
  - decoded pixels are byte-identical before and after
  - orientation and date are kept
  - no GPS, owner or serial tag remains
  - an unhandled layout raises rather than returning the input

  Then run `just validate-backend`
- [x] 2.2 [sonnet] Add `write_bytes(path, data, content_type)` to the `StorageAdapter` ABC and both adapters. On S3, read the current `VersionId` with `head_object`, put the object, then delete that version by `VersionId` when the bucket is versioned. Verify with adapter tests: a temporary directory for local, and a stubbed client for S3 versioned and unversioned. Then run `just validate-backend`

## 3. The `photo.details` job and holding photos back (PR 3)
Depends on: 2.

- [x] 3.1 [opus] Register `photo.details` (design D5) with `priority=50` and `max_concurrent=1`, and import its module from `app/main.py`. It:
  - reads the file, and derives suggestions only when `details_read_at` is null and the media is not `from_capture`
  - strips and writes back when anything changed, and updates `size_bytes`
  - sets `details_read_at` and `prepared_at`
  - notes `media.created` for each gallery legacy when it releases the photo

  Queue it from `confirm_upload` for images, with dedupe key `photo.details:{media_id}`, and stop noting `media.created` there for images. Add the hold-back to `can_read_media` and `readable_media_filters` (non-owners cannot read an image whose `prepared_at` is null). Add the span, metrics and log from the design. Verify with tests that:
  - another member gets 404 on detail and content, finds no list or snapshot entry, and sees no sync change before preparation, and gets all of them after it
  - the owner sees the photo throughout
  - a captured page is stripped and gets no suggestions
  - a failing strip leaves the photo held back after the last attempt
  - re-running the job never refills a dismissed suggestion
  - no coordinates are stored or logged
  - the world tripwire passes

  Then run `just validate-backend`
- [x] 3.2 [sonnet] Add `requeue(db, job)` to `app/jobs/`: under a row lock it resets a `failed` job to `queued` with `attempts = 0`, `run_after = now` and no error, and refuses any other status. Verify with tests for failed, running and succeeded jobs, then run `just validate-backend`
- [x] 3.3 [opus] Write the data migration that inserts one `photo.details` job row per confirmed image with `details_read_at` null. Use the job table's columns directly (kind, `status='queued'`, priority 50, payload, `max_attempts` 5, dedupe key) with `ON CONFLICT DO NOTHING`, and leave `prepared_at` untouched. Its downgrade deletes only queued jobs of this kind. Verify on a compose database seeded with images, including a captured page, that:
  - the migration is idempotent
  - existing photos stay visible to members throughout
  - the worker drains the jobs and the files lose their GPS

## 4. Photo details in the contract (PR 4)
Depends on: 3.

- [x] 4.1 [sonnet] Add World `getMedia` (GET `…/media/{media_id}`), returning `WorldMedia` with owner-only `preparing`, `preparation_failed` and `suggestions`. Add `WorldMedia.preparing` to the snapshot for the owner. Add `updateMediaDetails` (PATCH `…/details`, edit under `require_media_manage`, dismiss owner only, notes `media.updated`) and `retryMediaPreparation` (POST `…/preparation`, owner only, 409 unless failed, using `requeue`). Verify with route tests for the owner, another member, an admirer and a non-member, that suggestions never appear to non-owners, and that dismissing clears the column. Then run `just validate-backend`
- [x] 4.2 [haiku] Run `just world-openapi` and `just world-sdk`, add SDK wrappers in `apps/web/src/sdk/world/`, and commit. Verify that the `world-contract` check passes locally, then run `just validate-backend` and `just validate-frontend`

## 5. Descriptions (PR 5)
Depends on: 4.

- [x] 5.1 [owner] Review the description prompt in design D6 for faithfulness and tone, and approve the model and price estimate in the proposal's Impact section
- [x] 5.2 [sonnet] Add `app/services/photos/describe.py` with the prompt as a module constant, `PHOTO_DESCRIPTION_MODEL_ID` (default `claude-haiku-5-5`), and the `photo.describe` handler (D6): `priority=60`, `max_concurrent=1`, `needs_provider="llm_images"`, no dedupe key. It fits the image with `prepare_page_image`, calls `generate()` with `max_tokens=300`, writes `derived_texts(kind=description, requested_by_user_id)`, and calls `record_usage(operation="photo.describe", images=1, …)`. Add `PHOTO_DESCRIBE` to `config/ai_rate_limits.py`. Add a `delete_derived_text` service. Verify with tests using a fake provider:
  - one ledger row with `images=1`
  - waiting with no provider, with the photo unaffected
  - a second request while one is queued, or after one is ready, starts no job
  - a request after removal writes a new description

  Then run `just validate-backend`
- [x] 5.3 [sonnet] Add `requestMediaDescription` (202; contributor or owner only; 429 with `Retry-After`; returns the current state when one exists or is on its way, under a media row lock) and `removeMediaDescription` (requester or owner). Add `description_status`, `can_describe` and `can_remove_description` to `getMedia`. Verify with route tests for each role and for removal by a third member being refused, then regenerate the contract and SDK as in 4.2 and run `just validate-backend`
- [x] 5.4 [main] With a real provider in the compose stack, describe three fixtures (people at a picnic, a handwritten sign, a landscape). Record whether each description names no one, transcribes the sign and stays under 80 words. Adjust the prompt with the owner if not
  - **Result (2026-12-13, compose + Bedrock `claude-haiku-5-5`): not met, prompt change needs the owner.** None of the three names anyone, the sign is transcribed exactly ("LEMONADE / 25 cents a cup / Back at 3 o'clock", 31 words), the landscape is 70 words. The picnic (a public-domain 1918 photo of three people) runs **121 and 122 words** on two requests, and 107-120 on four direct trials, over the 80-word limit in the approved prompt. `max_tokens=300` does not stop it.
  - Offline trial of candidate wording, not applied: replace "in at most 80 words" with "in no more than three sentences and 60 words in total. Choose the few most important things; leave out small details." Picnic 62, 71, 76 words; sign 28-29; landscape 37-43 (three runs each). "At most 50 words" alone still gave the picnic 81-93.
  - **Applied 2026-12-14 (owner decision):** `PHOTO_DESCRIPTION_PROMPT` now says "in no more than three sentences and 60 words in total. Choose the few most important things; leave out small details." (design.md and the prompt test updated). Re-run through the real job on compose + Bedrock, three requests each: picnic 70, 59, 75 words; sign 30, 26, 34 with the three lines transcribed exactly; landscape 39, 46, 39. None names anyone. The picnic is the closest to the limit (75 of 80), so watch it with real family photos. The sign was rendered locally; no photo of real handwriting was tested.

## 6. Another member's gallery photo on a story (PR 6)
Depends on: 3.

- [x] 6.1 [opus] Widen `attach()` in `services/attachments.py` (design D7). Besides the author's own media, accept as `illustration` only a confirmed, prepared image the author may read, in the gallery of one of the story's legacies, that is not a recording or `from_capture`. Set `added_by` to the attaching user. Let `detach()` accept the media owner for attachments of their own media. Keep `can_read_media`'s story-reader path and `readable_media_filters` counting only `added_by = owner_id`. Verify with tests:
  - attaching another member's gallery photo succeeds
  - the same photo from outside the story's galleries, or with role `source`, gets 422
  - a linked-legacy reader of the story gets 404 for the photo and sees no attachment in the list
  - a gallery member sees it on the story
  - the owner can detach it, and a third member cannot
  - deleting the photo removes it from another member's draft
  - the world tripwire passes

  Then run `just validate-backend`
- [x] 6.2 [sonnet] In `compute_world_view`, list on each readable story every attachment whose media the caller may read, including non-owner attachments. Add `owned_by_other` to each file in `compute_story_audience`. List such attachments by media id without the file in the author's export. Verify with snapshot tests for a gallery member, a linked-legacy reader and a 304 when an unseen non-owner attachment is added, plus audience and export tests. Then regenerate the contract and SDK as in 4.2 and run `just validate-backend`
- [x] 6.3 [sonnet] In the web audience preview, say "Only members of {legacy} can see this photo" for a file with `owned_by_other`. Verify with component tests, then run `just validate-frontend`

## 7. Inline images become attachments (PR 7)
Depends on: 6.1 for the gallery-photo case. The own-media case can merge first, behind the same helper.

- [x] 7.1 [opus] Add `app/services/photos/inline.py` (design D10). It extracts media ids from Markdown image links in a story body, for `/api/media/{uuid}/content` (absolute or relative) and the direct storage form, sharing a regex with `normalize_media_urls_for_story_content`. It decides eligibility with the same check `attach()` uses. Verify with tests for:
  - each URL form
  - the author's own image
  - another member's gallery photo
  - another member's private photo
  - audio
  - a missing id
  - duplicates and order
  - the 50-attachment cap

  Then run `just validate-backend`
- [x] 7.2 [sonnet] Add `sync_inline_attachments(db, story)` and call it, in the same transaction, after each content write: `add_story`, `update_story`, `story_version.create_version`, `restore_version`, `promote_draft_at_boundary` and `story_evolution._restore_base_version`. It adds `illustration` attachments through `attach()` and never detaches. Verify with tests on each path, that a removed inline image stays attached, that an ineligible image is skipped, and with the world tripwire. Then run `just validate-backend`
- [x] 7.3 [opus] Register the one-shot `story.inline_backfill` kind. It walks stories by id in batches of 200 with a cursor in its payload, applies 7.1's rule through `attach()`, heartbeats, reschedules between batches, and logs counts only. Write the data migration that inserts its single job row with dedupe key `story.inline_backfill:v1`. Verify on a seeded compose database that:
  - a second run adds nothing
  - a member who can read a published story but is in no gallery can open its author's inline photo only after the run
  - the run completes on 1,000 stories

## 8. Photo questions (PR 8)
Depends on: 3, 6.2, 7.

- [x] 8.1 [owner] Review the `photo_untold` phrasings and reason in design D8
- [x] 8.2 [sonnet] Add the `photo_untold` entry to `app/config/question_catalog.yaml` (no `{entity}`) and to `RULE_NAMES` in `catalog.py`, after `object_untold`. Verify with catalog tests, then run `just validate-backend`
- [x] 8.3 [opus] Add the `photo_untold` rule (design D8) over `view.media` and `{a.media_id for s in view.stories for a in s.attachments}`. Add `media_id` to `GapCandidate`, `RankedGap` and `WorldQuestionGap`. Rename `gap_key`'s `node_id` to `subject`. Add `RULE_ANSWERS` so this rule's questions carry `("story", "recording")`. Order within the rule by newest photo. Verify with tests on the real view:
  - a gallery photo with no story fires for an advocate who did not upload it
  - a photo attached to a readable published story, by its owner or by another author, does not fire
  - a photo attached only to another member's `personal` story fires, with an identical body and ETag before and after that attachment
  - a photo visible only through an unreadable story is absent
  - a held-back photo fires for no one
  - keys are equal across members and do not contain the media id
  - other questions keep all three answer types
  - an admirer gets an empty list

  Then run `just validate-backend`
- [x] 8.4 [haiku] Regenerate the contract and SDK as in 4.2. Add a photo question to the inline fixtures in `features/questions/components/QuestionCard.test.tsx` and `features/questions/hooks/useQuestions.test.ts`, and update their `answer_with` values to include `recording`. Run `just validate-frontend`

## 9. Recording captures carry photos (PR 9)
Depends on: 6.1.

- [x] 9.1 [sonnet] Add `illustrations: list[UUID]` (max 10) to `RecordingCaptureCreate` and a nullable `captures.illustration_media_ids` JSON column (migration). Check each id with `attach()`'s rule at create (422 before anything is stored). In `capture/draft.py`, attach each id as `illustration` after the source, skipping and logging any that no longer pass. Verify with tests for a gallery photo, a photo the member may not attach (422, nothing stored), and a photo deleted before the draft. Regenerate the contract and SDK as in 4.2, then run `just validate-backend`

## 10. Web: bulk uploader (PR 10)
Parallel with: 1–9. 10.2's badge waits for 4.2.

- [x] 10.1 [sonnet] Add `putUploadWithProgress(upload, file, {signal, progress})` to `sdk/world/attachments.ts` using `XMLHttpRequest`, with no ETag requirement. Add `features/media/hooks/useGalleryUpload.ts` (design D1), shaped like `useAddPhotos` but with three concurrent transfers, `gallery: true`, and no attach. Add `features/media/components/BulkPhotoUploader.tsx`: `multiple` selection, drag and drop kept from `MediaUploader`, a cap of 50 with a calm overflow line, per-file client checks with a HEIC message, per-file states and progress, retry and remove, a leave-page prompt while uploads run, and `mediaKeys.list` invalidation on each confirm. Use inline `role="status"` text, not toasts. Verify with hook and component tests:
  - twelve files
  - one failure, then retry
  - 60 files
  - HEIC
  - a network error mid-transfer
  - the leave prompt

  Then run `just validate-frontend`
- [x] 10.2 [sonnet] Replace `MediaUploader` with `BulkPhotoUploader` in `MediaSection`. Leave `ImagePicker`, the editor toolbar and `MediaTool` alone. Show "Preparing" on the uploader's own thumbnails while `preparing` is true (once 4.2 has merged). Verify with `MediaSection` tests, add a Playwright scenario uploading three files with mocked routes, then run `just validate-frontend`

## 11. Web: photo details panel (PR 11)
Depends on: 4, 5.

- [x] 11.1 [sonnet] In `MediaDetailPanel`, read the photo through `getMedia`. For the uploader only:
  - show the date and place suggestions with "Use" and "Dismiss" (both through `updateMediaDetails`)
  - show "Preparing", and "We couldn't prepare this photo" with "Try again" and "Remove"

  For everyone who can read it, replace the "AI Insights / Coming soon" placeholder with the description under "Described automatically". Offer "Describe this photo" when `can_describe`, a calm waiting line, and "Remove" when `can_remove_description`. Use the description as `alt` in `MediaThumbnail` and the panel, falling back to the caption, then "Photo". Verify with panel tests for the owner, another member, an admirer, and the waiting and failed states, then run `just validate-frontend`

## 12. Web: photo question card, edit page and recorder (PR 12)
Depends on: 8, 9; 4.2 for `getMedia`.

- [x] 12.1 [sonnet] Give `QuestionCard` a photo variant. When `gap.media_id` is set, it:
  - shows the photo through `getMedia` with caption, date and location, using the description as alt text
  - labels the write button "Tell the story of this photo" and passes `attachMediaIds`
  - passes `photo: {media_id}` to the recorder route

  Show "Talk it through" only when `answer_with` includes `conversation`. Move to the next question when the photo is gone. Verify with component tests for both variants, the missing photo, and no count shown
- [x] 12.2 [sonnet] Have `StoryEditPage` accept `attachMediaIds` in navigation state and pass them to `AttachmentStrip` as pending tiles marked "Not attached yet", each removable. In `runCreate`, after creating the draft, attach each pending photo through `attachMedia` as `illustration`, then record the answer. A failed attach keeps the draft and shows the strip's existing retry. Verify with edit-page tests (no write before first input, attach after create, attach failure keeps text, removed photo not attached), add a Playwright scenario from the photo card, then run `just validate-frontend`
- [x] 12.3 [sonnet] Have `RecordingPage` accept `photo: {media_id}` in its state, show the photo above the question, and send `illustrations: [media_id]` with `createCapture`. Verify with recorder tests that the photo is shown and sent, and that leaving without keeping sends nothing, then run `just validate-frontend`

## 13. Docs (PR 13)
Depends on: 4, 5, 6, 7, 8, 9.

- [x] 13.1 [haiku] Add a photos section to `apps/docs/docs/developer-guide/world-api.md`. Cover preparation and hold-back, suggestions, `getMedia` and `updateMediaDetails`, descriptions and their waiting state, attaching another member's gallery photo (grants nothing), photo questions with `media_id` and answer types, `illustrations` on recording captures, and inline images becoming attachments. Update `CLAUDE.md`'s World API paragraph only if a rule there changes. Verify that `just docs-build` succeeds

## 14. Verification and archive
Depends on: 1–13.

- [ ] 14.1 [main] In the compose stack, as an `advocate`, upload twelve photos to a legacy, including one iPhone JPEG with GPS, one scan with no EXIF and one HEIC. Record:
  - the per-file progress and the HEIC message
  - the time until each photo stopped "Preparing"
  - with `exiftool` (or Pillow), that the downloaded iPhone photo has no GPS and the same orientation
  - **Result (2026-12-13, API level):** eleven JPEGs were accepted and each stopped "Preparing" after 2.2-2.6 s (12 uploads in one burst). The HEIC was refused at `createMediaUpload` with 400 "Content type 'image/heic' not allowed. Allowed: image/jpeg, image/png, image/gif, image/webp". The stored iPhone JPEG has an empty GPS directory, no camera owner, orientation 6 unchanged, Make/Model and DateTimeOriginal kept, byte-identical pixels and the same size (edited in place). The no-EXIF scan came back unchanged and offered no suggestion.
  - **Not observed:** per-file progress bars and the client-side HEIC message are browser behaviour. No signed-in browser was available (see the local signed-in checks note), so they rest on the mocked web tests. Check them on staging.
- [x] 14.2 [main] As a second member, open the gallery while a new upload is being prepared. Record that:
  - the photo is absent, its content URL is refused, and a World sync does not contain it
  - afterwards it appears in all three
  - no suggestion is visible to this member
  - **Result (2026-12-13, API level):** straight after confirm, as the second member: `getMedia` 404, content 404, snapshot lacks it, while the uploader's snapshot has it with `preparing: true`. Once prepared (0.4 s): `getMedia` 200, content 307, snapshot and a delta from the earlier cursor both contain it, and `suggestions` is absent for this member while the uploader still sees `{taken_on: 2019-07-04, place: "near Dayton, Ohio, United States"}`.
- [x] 14.3 [main] As the uploader, use the date suggestion on one photo and dismiss the place on another. Record the result for both members, and that the knowledge layer gained no entity or claim
  - **Result (2026-12-13, API level):** using the date set `date_taken` 2019-07-04 and left the place suggestion; dismissing the place left `location` null and the date suggestion. The second member sees the date on the first and nothing else, with no suggestion on either. `kg_nodes`, `kg_claims` and `kg_claim_evidence` counts were 5, 6 and 6 before and after.
- [ ] 14.4 [main] Ask for a description of the picnic fixture. Record:
  - the text, the "Described automatically" label, the `ai_usage_events` row and the alt text
  - that after removing it a new one can be asked for
  - with the provider unset, the waiting line
  - **Result (2026-12-13, compose + Bedrock):** `ready` in 3-4 s with a text under "Described automatically" (see 5.4 for the picnic text and length); `model` `us.anthropic.claude-haiku-5-5`; `ai_usage_events` rows with operation `photo.describe`, provider `bedrock`, one image and 730-1,656 input and 66-220 output tokens. The owner removed it (204; a member who did not ask was refused with 403) and a new request answered 202 and wrote a new text. With `AI_LLM_PROVIDER=none` the request answered 202, the job parked `waiting` with reason `no_provider`, and the photo stayed readable and editable.
  - **Not observed:** the label text and the alt text in the page (browser). Both rest on the web tests.
- [ ] 14.5 [main] As a second member, find a photo question about the first member's photo on the dashboard and in the legacy sidebar. Record the card's photo and controls (no "Talk it through"). Choose "Tell the story of this photo", type a sentence, publish to the legacy, and record:
  - the story carries the photo as an illustration
  - the question is gone for this member, and for a third member who can read the story
  - a reader reaching the story only through a linked legacy sees it without the photo and gets 404 for the photo, and the audience preview named the gallery
  - the photo's owner can detach it

  As an `admirer`, record that no photo question is shown
  - **Result (2026-12-13, API level):** `listQuestions` (limit 20) returned 13 `photo_untold` questions to the second member and to the owner, one per prepared gallery photo (the third member also had the picnic question), with `answer_with: [story, recording]` and `gap.media_id`. The admirer got none (`can_review: false`). After the second member created a story, attached the picnic photo as an illustration and answered, the question was gone for the second member, the third member and the owner. The audience preview had `owned_by_other: true` and `gallery_audiences` naming the legacy. A reader in a second legacy linked by an active link (both share modes `all`) read the story (200), its payload had no trace of the photo, and the photo's content answered 404. The owner detached the photo (204) and the question came back.
  - **Found and fixed (2026-12-14, owner decision):** `respondToQuestion` answered 404 for a photo question once its photo was attached, so the editor's `recordQuestionResponse` after `attachAll` failed and was only logged (`StoryEditPage.tsx`). The route now also accepts an `answered` reply that names the caller's own story with the photo attached (`story_tells_photo_question`, key recomputed from each attached photo). Tests in `TestRespondPhotoQuestion`; spec delta in `specs/world-questions`; contract and SDK regenerated; docs updated. Re-checked over HTTP: attach, then `answered` with the story answers 200 and writes the row; the same key with a story lacking the photo, a `put_away`, or a made-up key answers 404; after the owner detaches the photo the question stays hidden for that member.
  - **Not observed:** the card's photo and controls on the dashboard and sidebar (browser).
- [ ] 14.6 [main] Choose "Say it out loud" on a photo question, record and keep. Record that the recorder showed the photo, and that the draft carries the recording as source and the photo as illustration. Then delete the photo as its owner and record that it is gone from that draft
  - **Result (2026-12-13, compose + Whisper `faster-whisper-tiny`):** a 7 s m4a through the parts flow, `createCapture` with `illustrations: [photo]` and the question id: ready in 6 s, transcript "We spread the cloth by the river and mother poured the tea. It was the summer of 1918 and everyone was there." The draft's attachments were the recording (`source`, position 0) and the photo (`illustration`, position 1). A non-owner delete answered 403; the owner's answered 204, after which the draft kept only the recording and the photo's question was gone.
  - **Not observed:** that the recorder page shows the photo (browser).
- [x] 14.7 [main] Before deploying group 7 locally, write a story with one of your own photos inline, one of another member's gallery photos and one of another member's private photos. After the backfill, record that the first two are attached, the third is not, and that removing the first from the body leaves it attached
  - **Result (2026-12-13, compose):** a story saved with the three images inline attached the author's own and the other member's gallery photo as illustrations and skipped the other member's private one (`story.inline_synced attached 2, skipped 1`). The group 7 migration had already run here, so the backfill was re-run by re-queueing its job (`story.inline_backfill:v1`) after clearing the story's attachments: it restored the same two (`batch stories 10, attached 2, skipped 1`). Removing the own image from the body left it attached.
- [x] 14.8 [main] Capture a letter page photographed with a phone that records location. Record that the stored page has no GPS, carries no suggestion, and that the capture's draft and transcription behave as before
  - **Result (2026-12-13, compose + Bedrock):** the GPS letter page (rendered locally, EXIF GPS and owner set) uploaded privately, `page` capture ready in 3 s with the transcription of the letter and an author-only draft with the page as `source`. The stored page has an empty GPS directory, no owner and orientation kept, and `getMedia` carries no suggestions once the capture exists. (Before `createCapture` the uploader does see the suggestions, since pages are only marked at capture creation.) A description request on the page answers 409.
- [ ] 14.9 [owner] On a current iPhone (record the iOS version), upload a photo through Safari with location on in the picker options, and one with it off. Record whether GPS reached the server (the `had_gps` log field) and that HEIC arrived as JPEG
- [ ] 14.10 [owner] Ask someone who rarely uses a computer to upload a batch, say who will see a new photo and when, tell a photo's story out loud, and remove a description. Record where they needed help, and check their audience prediction from a second account
- [x] 14.11 [main] Staging: let both backfills run on staging's existing images and stories. Record:
  - the job count, drain time, task CPU, RDS CPU and `core_api_photo_details_total`
  - with `aws s3api list-object-versions`, that a previously uploaded photo with GPS has a single version and no GPS
  - the inline backfill's attached and skipped counts
  - **Result (2026-12-13, staging at `3a4924e`, read-only):** the migration ran at 00:07Z. Five `photo.details` backfill jobs drained in 3.5 s (00:07:58 to 00:08:01), then two later uploads were prepared; 7 `jobs.succeeded`, 0 `jobs.failed`. One backfilled photo had GPS (`had_gps: true, stripped: true`): its key has a single version, and the download has an empty GPS directory with orientation and DateTimeOriginal kept. The inline backfill ran once: 9 stories, 1 attached, 1 skipped. Task CPU averaged 12.8% and 16.6% for the two minutes around the start (peak 100%, which includes the new task starting), then 1-1.4%; memory 16-18%. The shared `mosaic-lean-db` instance averaged 4-6% CPU, with 13 connections. `core_api_photo_details_total` is a Prometheus metric and is not in CloudWatch, so the log counts above stand in for it.
- [x] 14.12 [main] ~~Staging capacity. With a 5,000-photo gallery, record the questions and snapshot p95. While a 50-photo batch prepares, run a recording capture and a page capture. Record the oldest waiting capture, peak task memory and database connections against the Phase 1 targets, and whether jobs need their own ECS task before prod~~ — dropped (owner decision 2026-12-14): a 5,000-photo staging gallery is not realistic at this stage of development. Revisit when galleries approach that size or before jobs and web traffic share a task in prod.
- [ ] 14.13 [main] Archive the change with `/opsx:archive` after the last PR merges
- [x] 14.14 [main] Copilot review of PR #218 (2026-12-14), two findings fixed before merge:
  - A cleaned file written but its replaced version not deleted left the GPS-bearing copy stored, because the retry saw nothing to strip and released. `write_bytes` now retries the version delete (3 tries) and logs `s3.old_version_delete_failed` before raising, and the `photo.details` job sweeps non-current versions of the key (`purge_old_versions`) on every run before it releases the photo.
  - A recovered recording lost its photo, since the photo id lived only in router state. It is now saved in the recorder metadata and restored with the question; if the capture is refused with 422 (photo removed meanwhile) the recording is kept without the photo.
  - Left as is: existing images stay readable until their cleanup job runs (D4), the description length is a prompt instruction only, and a place suggestion is lost when a retry follows a failed commit.
