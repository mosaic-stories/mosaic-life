Each group below is one PR (< 400 LOC, not counting the generated GeoNames table or regenerated contract files). Routing tags follow [Task routing](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md#task-routing). Cross-change dependencies name the change: A is `story-attachments`, C is `page-to-story`. Items assume the recommended option for every open question. Revise them after the owner answers.

## 1. Media columns and town table (PR 1)
Depends on: A (media read rule merged), C (jobs and Pillow merged). Parallel with: 5, 7.

- [ ] 1.1 [sonnet] Add `prepared_at`, `details_read_at`, `suggested_taken_on` and `suggested_place` to `Media`. Write the Alembic revision with `prepared_at = created_at` for existing rows, and make confirm set `prepared_at` for non-image media. Verify with `alembic upgrade head`, `downgrade -1` and `upgrade head` on the compose database, then run `just validate-backend`
- [ ] 1.2 [sonnet] Add `scripts/build_geonames_table.py`. It downloads `cities15000`, `admin1CodesASCII` and `countryInfo`, writes `app/data/geonames/towns.tsv.gz` (name, region, country, lat, lon) with a header recording source, licence (CC BY 4.0) and date, and commits the output. Add `app/services/photos/places.py`: a cached loader plus `nearest_place(lat, lon)` applying the 50 km and 150 km bands in design D3. Verify with tests for a point in Dayton, a point at sea, a point 100 km from any town and a point near a border, then run `just validate-backend`
- [ ] 1.3 [haiku] Add the GeoNames attribution to `apps/docs/docs/` (credits page) and to the web app's about or credits text. Verify that `just docs-build` succeeds

## 2. Reading details and removing location (PR 2)
Depends on: 1; C (`read_bytes`, handler registry); A (`can_read_media` and its bulk criteria).

- [ ] 2.1 [opus] Add `app/services/photos/metadata.py`. It reads the date (`DateTimeOriginal`, then `DateTimeDigitized`, ignoring out-of-range values) and decimal GPS from Pillow's `Exif`. Add `app/services/photos/strip.py` for segment-level removal of GPS IFD, `CameraOwnerName`, `BodySerialNumber` and location-bearing XMP, for JPEG APP1, PNG `eXIf`/`iTXt` and WebP RIFF chunks, with no re-encode. Add fixtures: iPhone JPEG, Android JPEG, PNG with `eXIf`, WebP with EXIF, an XMP-only JPEG, and a file with no metadata. Verify with tests that decoded pixels are byte-identical before and after, orientation and date are kept, no GPS or owner or serial tag remains, and an unhandled layout raises rather than returning the input. Then run `just validate-backend`
- [ ] 2.2 [sonnet] Add `StorageAdapter.write_bytes(path, data, content_type)` to the S3 and local adapters. Have S3 also delete the replaced object version, by `VersionId`, when the bucket is versioned. Verify with adapter tests (moto or a stubbed client for S3, a temporary directory for local)
- [ ] 2.3 [opus] Register the `photo.details` handler (design D5) at low priority with `max_concurrent` 1. It reads, derives suggestions, strips and writes back when changed, updates `size_bytes`, sets `details_read_at` and `prepared_at`, and notes a `media` world change for each of the photo's legacies when it becomes visible. Queue it with dedupe key `photo.details:{media_id}` from both confirm paths for images. Add the hold-back condition to A's `can_read_media` and its bulk criteria, so non-owners cannot read an image with `prepared_at` null. Add the span, metrics and log from the design's Observability section. Verify with tests that:
  - another member gets 403 on detail and content, and an absent list entry, before preparation, and access after it
  - the owner sees the photo throughout
  - a failing strip leaves the photo held back after the last attempt
  - re-running the job never refills a dismissed suggestion
  - no coordinates are stored or logged

  Then run `just validate-backend`
- [ ] 2.4 [opus] Write the data migration that inserts one `photo.details` job for each existing image whose `details_read_at` is null, using the dedupe key, and leaves `prepared_at` untouched. Verify on a compose database seeded with images that the migration is idempotent, its downgrade deletes only queued jobs of this kind, existing photos stay visible to members throughout, and the worker drains the jobs

## 3. Details in the contract (PR 3)
Depends on: 2; A (World media read).

- [ ] 3.1 [sonnet] Add `preparing`, `preparation_failed` and owner-only `suggestions` to A's World media read. Add `updateMediaDetails` (PATCH `…/details`, with dismiss limited to the owner; A ships no media update) and `retryMediaPreparation` (POST `…/preparation`, owner only, failed only). Verify with route tests for owner, another member, an admirer and a non-member, that suggestions never appear to non-owners, and that dismissing clears the column. Then run `just validate-backend`
- [ ] 3.2 [haiku] Run `just world-openapi` and `just world-sdk`, add SDK wrappers in `apps/web/src/sdk/world/`, and commit. Verify that the `world-contract` check passes locally, then run `just validate-backend` and `just validate-frontend`

## 4. Descriptions (PR 4)
Depends on: 2; C (`generate()` with image input, `derived_texts` with `requested_by_user_id`, `listDerivedTexts`, `ai_usage_events`, job priority, image fitting helper). Parallel with: 5.

- [ ] 4.1 [owner] Review the description prompt in design D6 for faithfulness and tone, and approve the model and price estimate in the proposal's Impact section
- [ ] 4.2 [sonnet] Add `app/services/photos/describe.py` with the prompt as a module constant, `PHOTO_DESCRIPTION_MODEL_ID` (default `claude-haiku-5-5`), and the `photo.describe` handler (D6), registered at low priority with `max_concurrent` 1. It writes `derived_texts(kind=description, requested_by_user_id)` and an `ai_usage_events` row for the requester, and it waits through C's `waiting` state when no provider is configured. Add the `photo_describe` rate-limit bucket (30 per hour). Verify with tests using a fake provider: one ledger row with `images=1`, waiting with no provider and the photo unaffected, and the dedupe key preventing a second description
- [ ] 4.3 [sonnet] Add `requestMediaDescription` (202, contributor or owner only, 429 with `Retry-After`) and `removeMediaDescription` (requester or owner), and add `description_status`, `can_describe` and `can_remove_description` to A's World media read. The text itself is read through C's `listDerivedTexts`. Verify with route tests for each role and for removal by a third member being refused, then regenerate the contract and SDK as in 3.2 and run `just validate-backend`
- [ ] 4.4 [main] With a real provider in the compose stack, describe three fixtures (people at a picnic, a handwritten sign, a landscape) and record whether each description names no one, transcribes the sign and stays under 80 words. Adjust the prompt with the owner if not

## 5. Inline images become attachments (PR 5)
Depends on: A (attach service and `story_attachments`). Parallel with: 2, 3, 4.

- [ ] 5.1 [opus] Add `app/services/photos/inline.py` (design D7a). It extracts media ids from a story body: `/api/media/{uuid}/content` and the direct storage forms, sharing a parser with `normalize_media_urls_for_story_content` in `services/story.py`. It also decides which ids may be attached: an existing image owned by the story's author and not already attached. Verify with tests for each URL form, someone else's media, audio media, a missing id, duplicates and order, then run `just validate-backend`
- [ ] 5.2 [sonnet] Call the sync after every content write (story create and update, version restore, evolution accept), in the same transaction. It adds `illustration` attachments through A's attach service and never detaches. Verify with tests on each path, that a removed inline image stays attached, that someone else's image is skipped, and with the world tripwire, then run `just validate-backend`
- [ ] 5.3 [opus] Write the backfill data migration. It walks every story in batches, applies 5.1's rule, attaches through A's service with positions following body order, logs counts of attached and skipped (never ids or text), and has a no-op downgrade. Verify on a seeded compose database that a second run adds nothing, that another member can open an inline photo of a public story only after the run, and that the migration completes on a database with 1,000 stories

## 6. Photo questions (PR 6)
Depends on: 2, 5; A (snapshot `WorldMedia` with `in_gallery`, and `attachments`). Parallel with: 4.

- [ ] 6.1 [sonnet] Add the `photo_untold` rule entry to `app/config/question_catalog.yaml` (phrasings without `{entity}`, and a reason), and have the catalog loader accept it in `RULE_NAMES` with its placeholder set. Mark the copy for owner review. Verify with catalog tests, then run `just validate-backend`
- [ ] 6.2 [opus] Add the `photo_untold` rule over `view.media` and `view.attachments` (design D7). Add `media_id` to `GapCandidate`, `RankedGap` and `WorldQuestionGap`, rename `question_key`'s `node_id` parameter to `subject`, give the rule `answer_with=("story",)`, and order it after `object_untold` by newest photo. Verify with tests on the real view:
  - a gallery photo with no story fires for an advocate
  - a photo attached to a readable published story does not fire
  - a photo attached only to another member's `personal` story fires, with an identical body and ETag before and after that attachment
  - a photo visible only through an unreadable story is absent
  - a held-back photo fires for no one
  - keys are equal across members and do not contain the media id
  - an admirer gets an empty list

  Then run `just validate-backend`
- [ ] 6.3 [haiku] Regenerate the contract and SDK as in 3.2, and update the World API fixtures in `features/knowledge/testing.ts` and `sdk/world/testing.ts` with a photo question. Run `just validate-frontend`

## 7. Web: bulk uploader (PR 7)
Depends on: A (World upload and confirm operations and SDK wrappers). Parallel with: 1–6.

- [ ] 7.1 [sonnet] Add `features/media/components/BulkPhotoUploader.tsx` and a `useBulkUpload` hook (design D1). It provides `multiple` selection and drop, a cap of 50 with a calm overflow line, per-file client checks with a HEIC message, three concurrent transfers through `XMLHttpRequest` with `upload.onprogress`, World request and confirm through the SDK, per-file states, retry and remove, a leave-page prompt while uploads run, and cache insertion on confirm. Use inline `role="status"` text, not toasts. Verify with component and hook tests: twelve files, one failure then retry, 60 files, HEIC, a network error mid-transfer, and the leave prompt. Then run `just validate-frontend`
- [ ] 7.2 [sonnet] Replace `MediaUploader` with `BulkPhotoUploader` in `MediaSection` for members who can add media, and leave `ImagePicker` and the editor toolbar alone. Show "Preparing" on the uploader's own thumbnails while `preparing` is true (once group 3 has merged; until then, hide the badge). Verify with `MediaBrowser`/`MediaSection` tests, add a Playwright scenario uploading three files with mocked routes, then run `just validate-frontend`

## 8. Web: photo details panel (PR 8)
Depends on: 3, 4.

- [ ] 8.1 [sonnet] In `MediaDetailPanel`, for the uploader only, show the date and place suggestions with "Use" and "Dismiss" (Use writes the formatted value and dismisses). Show "Preparing" and "We couldn't prepare this photo" with "Try again" and "Remove". Show the description under "Described automatically", with "Describe this photo" for contributors, a calm waiting line, and "Remove" for the requester or owner. Use the description as `alt` in `MediaThumbnail` and the panel, falling back to caption, then "Photo". Verify with panel tests for the owner, another member, an admirer, waiting and failed states, then run `just validate-frontend`

## 9. Web: photo question card and edit page (PR 9)
Depends on: 6; A (attachment list component and World attach operation).

- [ ] 9.1 [sonnet] Give `QuestionCard` a photo variant. When `gap.media_id` is set, show the photo through the World media read with caption, date and location, use the description as alt text, show "Tell the story of this photo", hide "Talk it through", and move to the next question when the photo is gone. Verify with component tests for both variants, the missing photo, and no count shown
- [ ] 9.2 [sonnet] Have `StoryEditPage` accept `attachMediaIds` in navigation state. It shows the photos above the body with A's attachment list in a not-yet-attached state, with remove. On first input it creates the draft, attaches each photo as `illustration` through the SDK, then records the answer. A failed attach keeps the draft and shows a retry. Verify with edit-page tests (no write before first input, attach after create, attach failure keeps text, removed photo not attached), add a Playwright scenario from the photo card, then run `just validate-frontend`

## 10. Docs (PR 10)
Depends on: 3, 4, 5, 6.

- [ ] 10.1 [haiku] Add a photos section to `apps/docs/docs/developer-guide/world-api.md` covering preparation and hold-back, suggestions, `updateMediaDetails`, descriptions and their waiting state, photo questions with `media_id` and answer types, and inline images becoming attachments. Update `CLAUDE.md`'s World API paragraph only if a rule there changes. Verify that `just docs-build` succeeds

## 11. Verification and archive
Depends on: 1–10.

- [ ] 11.1 [main] In the compose stack, as an `advocate`, upload twelve photos to a legacy, including one iPhone JPEG with GPS, one scan with no EXIF and one HEIC. Record the per-file progress, the HEIC message, and the time until each photo stopped "Preparing". Download the iPhone photo and record with `exiftool` (or Pillow) that it has no GPS and the same orientation
- [ ] 11.2 [main] As a second member, open the gallery during preparation of a new upload and record that the photo is absent and its content URL is refused. Record that it appears afterwards, and that no suggestion is visible to this member
- [ ] 11.3 [main] As the uploader, use the date suggestion on one photo and dismiss the place on another. Record the result for both members, and that the knowledge layer gained no entity or claim
- [ ] 11.4 [main] Ask for a description of the picnic fixture. Record the text, the "Described automatically" label, the `ai_usage_events` row and the alt text. With the provider unset, record the waiting line
- [ ] 11.5 [main] Open Overview and the legacy sidebar and record the photo question shown, its photo and its controls. Choose "Tell the story of this photo", type a sentence, and record that the draft carries the photo as an illustration and that the question is gone for this member but still offered to the second member. As an `admirer`, record that no photo question is shown
- [ ] 11.6 [main] Before deploying group 5 locally, write a story with one of your own photos inline and one of another member's. After the backfill, record that only your photo is attached, that a second member can open it from the story, and that removing it from the body leaves it attached
- [ ] 11.7 [owner] On a current iPhone (record the iOS version), upload a photo through Safari with location on in the picker options, and one with it off. Record whether GPS reached the server (the `had_gps` log field) and that HEIC arrived as JPEG
- [ ] 11.8 [main] Staging: run both backfills on staging's existing images. Record the job count, drain time, task CPU, RDS CPU and `core_api_photo_details_total`. Download a previously uploaded photo with GPS and record that it no longer has it. Record the inline-image migration's attached and skipped counts
- [ ] 11.9 [main] Archive the change with `/opsx:archive` after the last PR merges
