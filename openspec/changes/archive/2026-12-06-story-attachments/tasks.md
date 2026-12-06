Each group below is sized to land as one PR (< 400 LOC) and carries its own tests. Groups are ordered by dependency. Groups 1 to 8 ship with no visible change except D1's tightened media access (group 2). Groups 9 to 11 are the web app. Routing tags follow [Task routing](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md#task-routing). The owner selected option (a) for Q1–Q5 on 2026-12-05.

## 1. Schema (PR 1)

Depends on: none. Parallel with: none in this change. If `story-told-by` merges first, re-point the first revision's `down_revision` to the new head.

- [x] 1.1 [opus] Write the Alembic revision adding `media.confirmed_at` (nullable timestamptz, backfilled to `created_at` for every existing row) and the `story_attachments` table (design D2: composite primary key, role check, `range` JSONB with an object check, `added_by`, `created_at`, index on `media_id`, cascades). Add the `StoryAttachment` model in `app/models/story_attachment.py`, `Media.confirmed_at`, and register the model. Verify that `uv run alembic upgrade head`, `downgrade -1` and `upgrade head` round-trip on the compose database, and that existing media rows have `confirmed_at` set after upgrade
- [x] 1.2 [sonnet] Add model tests for the role check, the composite key, both cascades (story delete, media delete) and the range object check. Run `just validate-backend`

- [x] 1.3 [opus] Persist the originating legacy for new World uploads and durable cleanup entries independent of owner and media row lifetimes. Exercise migrations on pre-existing media, rollback and legacy deletion.

## 2. Media read rule (PR 2)

Depends on: 1.

- [x] 2.1 [opus] Add `app/services/media_access.py` with `can_read_media`, `require_media_read`, `readable_media_filters(access)` and `can_manage_media` (design D1, D3). Gallery membership is an `EXISTS`. Attached-story access goes through `can_read_story` plus the draft rule, and counts only attachments whose `added_by` is the media's owner. Emit the `authz.can_read_media` span and `AUTHZ_DECISIONS` reasons. Verify with a test matrix: owner; gallery member; member of two associated legacies; reader of an attached `private` story; the same story turned `personal`; another author's draft; a link-shared story; an unconfirmed item (owner sees it, others get 404); and an attachment made by a non-owner, which grants nothing
- [x] 2.2 [opus] Move every access decision in `services/media.py` and `routes/media.py` to the new module. Detail and content use `require_media_read`, and lists add the confirmed filter. `update_media`, tags and people use `can_manage_media`. Remove `_check_media_access` and every inline `LegacyMember` membership query there, including the three `scalar_one_or_none` sites. Add a test that greps `app/services` and `app/routes` for access queries on `MediaLegacy` outside `media_access.py`, and a test that a reader through a story cannot change a caption. Update existing media tests that expected 403 for unreadable media to expect 404. Run `just validate-backend` and `uv run pytest tests -k media`

- [x] 2.3 [opus] Enforce current grants on all protected media delivery paths and cap newly issued download links at 300 seconds. Verify with a controlled clock, including gallery thumbnails, legacy artwork, export content links and range requests after revocation.

## 3. Upload integrity (PR 3)

Depends on: 2.

- [x] 3.1 [sonnet] In `confirm_upload`, compare the stored size with the declared `size_bytes`. On a mismatch, delete the object, log `media.upload_size_mismatch` and answer 400. Set `confirmed_at` on success, and add `core_api_media_confirm_rejected_total{reason}`. Verify with tests for oversize, size mismatch, missing object and success (the `media-upload-integrity` scenarios), using the storage adapter test double
- [x] 3.2 [sonnet] Test that an unconfirmed upload is absent from `list_legacy_media` and `list_user_media` for its owner and others, and that a backfilled pre-existing row still lists. Run `just validate-backend`

## 4. Change log for media (PR 4)

Depends on: 2. Parallel with: 3 (different functions; rebase on whichever lands first).

- [x] 4.1 [sonnet] Write the Alembic revision that extends the `world_changes.ref_type` check constraint with `media`. Its downgrade deletes `media` rows, then restores the old constraint. Add `media` to `REF_TYPES`, `_COLLECTION_OF_REF` and `ChangedIds`. Verify the round-trip on the compose database and that `note_change(..., "media", ...)` commits
- [x] 4.2 [sonnet] Add `track_media_models` to `tests/world_tripwire.py` (design D6: `StoryAttachment` add/remove resolved to the story's legacies; `Media` on change to a `WorldMedia` field or delete, resolved to gallery legacies plus attached stories' legacies; `MediaLegacy` add/remove) and a `media_tripwire` fixture in `tests/conftest.py`. Verify with a test showing that an un-noted gallery caption change fails the tripwire
- [x] 4.3 [sonnet] Note `media.created`, `media.updated` and `media.removed` in the gallery write paths of `services/media.py` (confirm with a gallery association, metadata, tags, people, legacy association, delete), each for every gallery legacy, before commit. Opt the existing media tests into `media_tripwire` so they pass. Run `just validate-backend`

## 5. Attachment service (PR 5)

Depends on: 2, 4.

- [x] 5.1 [sonnet] Add attachment schemas to `app/schemas/world.py`: `AttachmentRole`, a discriminated `AttachmentRange` (`{start_ms, end_ms}` with `0 <= start_ms < end_ms`, or `{page >= 1}`), `WorldMedia` and `WorldAttachment`. Add `app/services/attachments.py` with `attach` (upsert; append position = max + 1 when none is given; limit 50) and `detach`, noting `story.updated` and `media.updated` for each of the story's legacies (design D2, D6). The service does not commit. Verify with unit tests for upsert, position, the limit and range validation
- [x] 5.2 [opus] Add authorization tests for `attach` and `detach`: non-author 403; non-author on another author's draft 404; media owned by someone else 422; unconfirmed media 422; a story not in the legacy 404; attaching never creates a `media_legacies` row. Run them under `media_tripwire` and `story_tripwire`. Run `just validate-backend`

## 6. World media operations (PR 6)

Depends on: 3, 5.

- [x] 6.1 [sonnet] Add `app/routes/world_media.py` with `createMediaUpload`, `confirmMediaUpload`, `getMediaContent`, `listStoryAttachments`, `attachMedia` and `detachMedia` (design D5), using `world_access`, `advocate` for writes, `WORLD_ACCESS_RESPONSES`, tag `world-media` and `x-experimental`. Mount the router in `main.py` and add the spans from the design's Observability section. Verify with route tests for each operation's success path, the admirer 403 on upload, content 404 for media outside the legacy, and a client-shaped flow: upload, PUT to the presigned URL (storage double), confirm, attach, list, fetch content
- [x] 6.2 [haiku] Run `just world-openapi` and `just world-sdk` and commit `contracts/world-v1.openapi.json` and `apps/web/src/sdk/world/schema.d.ts`. Verify that the `world-contract` check passes locally, then run `just validate-backend` and `just validate-frontend`

## 7. Snapshot, sync and events (PR 7)

Depends on: 4, 5.

- [x] 7.1 [opus] Extend `compute_world_view` with the two queries from design D6: readable media of this legacy via `readable_media_filters`, limited to gallery items and items attached to returned stories, and attachments of returned stories limited to those media. Add `WorldStory.attachments`, `WorldView.media` and `WorldPresent.media`, with media owners in `users` and `content_path` stable. Extend `build_delta` for changed media and the media attached to changed stories. Verify with tests for every `world-snapshot` scenario this change adds or modifies, including the source on another author's draft, the gallery photo, a repeated read answering 304, and a `personal`-story attachment leaving the caller's tag and sync unchanged
- [x] 7.2 [sonnet] Type `media.created`, `media.updated` and `media.removed` in `on_wake` for media in the subscriber's view, falling back to `sync` otherwise. Verify with event tests for the three new `world-events` scenarios
- [x] 7.3 [haiku] Regenerate the contract and SDK types as in 6.2, and run `just validate-backend` and `just validate-frontend`

## 8. Export and account deletion (PR 8)

Depends on: 2, 4. Parallel with: 5, 6, 7.

- [x] 8.1 [opus] In `delete_user_account`, collect the account's media storage paths before deletion and note `media.removed` for each item in its gallery legacies and in the legacies of any story it is attached to. Persist cleanup work transactionally before deleting rows, then attempt cleanup after commit (D8). Test interrupted and repeated attempts against the same key, including individual withdrawal. Verify with tests that the files are deleted on the storage double, that a failing delete still completes the account deletion and increments the counter, and that another member's synced snapshot loses the removed gallery photo
- [x] 8.2 [sonnet] Extend the export (`services/settings.py`): media items gain `caption`, `date_taken`, `location`, `era`, `confirmed_at` and `content_url` (the absolute `/api/media/{id}/content` URL). Add a `story_attachments` section for the member's own stories with role, position and range. Verify with an export test against the `media-access` export scenario, then run `just validate-backend`

## 9. Web: SDK and hooks (PR 9)

Depends on: 6.

- [x] 9.1 [sonnet] Add `apps/web/src/sdk/world/attachments.ts` (`createMediaUpload`, `putUpload` (a plain `fetch` PUT to the returned URL with the returned headers and no credentials), `confirmMediaUpload`, `listStoryAttachments`, `attachMedia`, `detachMedia`) and export them from `sdk/world/index.ts`. Add fixtures to `sdk/world/testing.ts`. Verify with SDK tests, including that the module names no `/api/world` path outside the generated client usage
- [x] 9.2 [sonnet] Add `apps/web/src/features/attachments/` with `useStoryAttachments`, `useAddPhotos` (per-file `uploading`/`failed`/`done`, sequential, `validateFile` reused, retry for one file) and `useDetach`, invalidating `['world-attachments', storyId]`. Verify with hook tests using the SDK test helpers, then run `just validate-frontend`

## 10. Web: edit page (PR 10)

Depends on: 9. Parallel with: 11.

- [x] 10.1 [sonnet] Add `AttachmentStrip` below `StoryEditor` in `StoryEditPage.tsx`: thumbnails with a remove control, an "Add photos" button opening a multi-select image picker, and an inline "Couldn't add this photo — Try again" per failed file (`role="status"`). On a new story, adding photos runs `runCreate` first. Copy stays in the product's warm register. Verify with page tests for adding before typing (draft created, photos attached), removing, a failed upload leaving text untouched, and the 390px layout
- [x] 10.2 [sonnet] Add a Playwright scenario in `apps/web/tests/e2e/` (mocked API as in `question-write.spec.ts`): open a new story, add a photo, confirm that a draft create request precedes the attach request, then remove it. Run `npm run test:e2e -- story-attachments` and `just validate-frontend`

- [x] 10.3 [opus] Add the server-backed audience preview and enforce the public-placement rule for capture sources. C supplies capture provenance on draft creation. Test public writes through each entry point, linked-legacy audience changes before confirmation and an existing gallery photo attached to a private story.
- [x] 10.4 [sonnet] Show “Only you can see this” on the private draft, identify any previously shared gallery photo, and display the named audiences and whole files before sharing. Verify with Playwright at phone width.

## 11. Web: read page (PR 11)

Depends on: 9. Parallel with: 10.

- [x] 11.1 [sonnet] Add `AttachedPhotos` to the reading page after the body and before `ReactionsRow` (design D9 (a)). Choosing a photo opens the existing `Dialog` with the image and its caption. Nothing renders for an empty list. Verify with component tests for two photos, the empty case and the dialog, and update `StoryReadPage.test.tsx` mocks. Run `just validate-frontend`

## 12. Docs (PR 12)

Depends on: 6, 7.

- [x] 12.1 [haiku] Add a "Media and attachments" section to `apps/docs/docs/developer-guide/world-api.md`: the six operations, the upload → confirm → attach flow, the media read rule in one paragraph, `content_path`, the `media` change kinds and events. Verify that `just docs-build` succeeds

## 13. Verification

Depends on: 1–12.

- [x] 13.1 [main] In the compose stack, as an `advocate`: open a new story, add a photo before typing, and record that the draft exists and the photo is attached. Type a sentence and publish as `private`. Record that the legacy's Media tab does not list the photo
- [x] 13.2 [main] As a second member of the same legacy: open the story and record the photo row and the dialog. Open `/api/media/{id}/content` for the photo and record the redirect. Have the author change the story to `personal`, then record that the same content request answers 404 and the story is gone from the second member's snapshot
- [x] 13.3 [main] As the author, attach a photo to a new draft, and as the second member record that `getWorld` with the previous tag answers 304 and the event stream sends nothing. Then, as a member of two legacies that share a gallery photo, open that photo and record success
- [x] 13.4 [main] Request an export as the author and record its media entries (with `content_url`) and `story_attachments`. Delete a throwaway account that owned a gallery photo and record that its object is gone from the bucket (rustfs console or `aws s3api head-object` against the local endpoint)
- [x] 13.5 [main] On staging: repeat 13.1 and 13.2, and record `core_api_story_attachments_total` and the duration of `GET /api/media/{id}/content` before and after
- [x] 13.6 [main] Verify origin mismatches are denied, the linked-legacy preview matches actual access, withdrawal immediately denies new reads and an old signed URL expires within five minutes. Record large-gallery snapshot and thumbnail read latency.
- [x] 13.7 [main] Archive the change with `/opsx:archive` after the last PR merges
