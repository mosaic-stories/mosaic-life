## Context

The design's "Current state" rows for Media, Media access, World API and Export, checked against `ecfd640`:

- **Media rows.** `media` belongs to its uploader (`owner_id`, cascade on user delete). It is linked to legacies through `media_legacies`, which is a legacy's gallery. It is also linked to tags and persons. `content_type` is the only type field. There is no confirmed state, so a presigned upload that was never confirmed looks like any other row. `ai_description` and `ai_insights` exist and nothing writes them.
- **Upload.** The browser PUTs directly to a presigned URL. `request_upload_url` inserts the row and its gallery associations before the upload. `confirm_upload` checks that the object exists and is under the 10 MB maximum, then overwrites `size_bytes`. It does not compare the stored size with the declared size, which `media-upload-integrity` requires.
- **Access.** `_check_media_access` (`services/media.py:863`) passes the owner, or any non-pending member of an associated legacy. Lists (`list_legacy_media`) and metadata updates (`update_media`) repeat the membership test inline. In three places (`:130`, `:911`, `:1064`) that test uses `scalar_one_or_none` over a membership query that matches one row per associated legacy, so a member of two associated legacies gets an error instead of access. Tag and people operations also go through `_check_media_access`, so read access currently implies edit access for them.
- **Stories and media.** There is no link between them. An image in a story body is Markdown pointing at `/api/media/{id}/content`, which redirects to a signed URL after the access check. That URL is signed for 15 minutes, using the task role's temporary credentials in production.
- **World API.** The snapshot (`compute_world_view`, seven queries) has no media. `world_changes.ref_type` is limited by a check constraint to `node`, `claim`, `story`, `user`, `legacy`, `member` and `state`. The view digest hashes every `WorldView` field, so anything added there is covered by the entity tag. `on_wake` types events for stories and claims only. Media writes note no change, and the tripwire tracks no media model.
- **Deletion.**
  - Story delete cascades to many tables and leaves media alone.
  - Legacy delete cascades `media_legacies`. Stories and media survive with their owners.
  - Account delete removes media rows through the `owner_id` cascade but never deletes the files. The bucket is versioned, and noncurrent versions expire after 90 days.
- **Export.** The export holds media metadata for the member's own uploads (id, filename, type, size, storage path), with no caption, date, place, era or file.
- **Web.**
  - `StoryEditPage` is one `max-w-3xl` column: title, visibility pills, `StoryEditor`. The draft is created on the first `handleChange`.
  - `StoryViewer` renders the body read-only.
  - Uploads go through `features/media` (`requestUploadUrl`, a `fetch` PUT, `confirmUpload`), one file at a time.
  - The production CSP already allows `blob:` and `https://*.amazonaws.com` for images and connections.

## Goals / Non-Goals

**Goals:**

- A story can carry media with a role, ready for the capture changes to attach sources.
- Principle 11 holds by construction: media uploaded for a story is never more visible than the stories it is attached to.
- One read decision for media on every surface, replacing the scattered checks and fixing the multi-legacy bug.
- Attaching is part of the World contract, so the capture changes and a future recorder app need no private path.
- The export offers the files, and account deletion removes them.

**Non-Goals:** as listed in the proposal. The main ones: audio, captures and jobs, picking existing gallery photos, and an export archive.

## Decisions

### D1: The media read rule (Open Question 1)

- **(a) Union, and attaching never adds to a gallery.** Readable by the owner, by non-pending members of any legacy whose gallery holds the item, or by anyone who may read a story to which the item's owner attached it (`story-access`, drafts author-only). Upload for a story creates the media with no gallery association.
  - Every source a capture or the edit page creates is visible exactly through its stories.
  - A photo already in a gallery keeps the audience it already had. Attaching it to a `personal` story neither widens nor narrows that audience.
  - Principle 11 is read as "attaching never makes media more visible than its stories make it". Gallery visibility is a separate act of sharing that the owner already made.
- **(b) Strict: once attached, only through stories.** Gallery association stops counting once an item is attached. A gallery photo attached to a draft would vanish from the gallery for everyone else, and reappear when the draft is published. That surprises members and couples two features that should not affect each other.
- **(c) An explicit scope column** (`gallery` | `story`) set by the owner, with a control to move between them. The data already says this: an item is in a gallery exactly when it has `media_legacies` rows. A column would duplicate it and need its own UI.

**Recommendation: (a).** Adding a photo to the gallery later is the existing "associate with a legacy" action. It stays an explicit, owner-only step.

**Owner decision, 2026-12-05.** New captures start visible only to the author. Before sharing with a named legacy, show every effective legacy audience, including active link grants, the files and derived text being shared, and any existing gallery audience. Public publishing of new captures is deferred. Enforce the capture restriction on the server across story publish, visibility updates and attachment writes. C persists capture provenance on the resulting story even after detachment. Reject attaching a capture source to a public story or assigning it as publicly visible legacy artwork. Ordinary stories retain their existing visibility choices. The author sees a preview derived from the same current grants as the read rule. If the effective audience expands before confirmation, refresh the preview and ask again.

**Capture rule implementation.** `app/services/capture_rules.py` decides what counts as a capture. `is_captured_story` is true today when the story has a `source` attachment; C adds its persisted provenance there. Before anything changes, the service answers 422 for:

- `public` on a captured story, through story create, story update and Evolve accept;
- a `source` attached to a public story, or a `source` that is legacy artwork;
- a capture source set as a legacy's profile or background image, whatever the legacy's visibility.

`getStoryAudience` (D5) is the preview. Its `audience_version` digests the visibility, each audience legacy with how it is reached, and the files. A story update or Evolve accept on a captured story may send it back as `confirmed_audience`. When the audience differs, the write answers 409 `{code: "audience_changed", message, audience}` with the refreshed preview and changes nothing. Without the token, writes behave as before.

Authorize each new media read and signed URL issuance against current grants, including thumbnails, direct content, exports and requests to resume playback. Cap media download URLs at 300 seconds from issuance across all signers. A new request using an existing URL is valid only until its expiry. Upload URL lifetimes are independent. Apply private, non-cacheable responses to protected content and redirects.

**Implementation.** New `app/services/media_access.py`:

- `can_read_media(db, media, user_id) -> tuple[bool, str]`. It checks the owner, then gallery membership (an `EXISTS`, which fixes the multi-row bug), then attached stories. For the stories it loads the stories the owner attached the item to and calls `can_read_story` on each, applying the draft rule from `require_story_read_access`. It emits `authz.can_read_media` with `decision` and `reason` (`owner`, `gallery_member`, `story_reader`, `none`), mirroring `authz.can_read_story`.
- `require_media_read(db, media_id, user_id) -> Media`. It answers 404 when the item is missing, unconfirmed (unless the caller is the owner), or unreadable. This changes today's 403 to 404 so existence is not disclosed, as for drafts.
- `readable_media_filters(access: KnowledgeAccess)` is the bulk criteria for one legacy. The conditions are: confirmed, and one of:
  - the caller is the owner
  - the item is in this legacy's gallery (World callers are already members)
  - an attachment by the owner exists on a story matching `readable_story_filters(access)` in this legacy

  The snapshot and the World attachment list use it. Like `readable_story_filters`, it uses no link filters, because link-shared stories belong to the other legacy's world.
- `can_manage_media(db, media, user_id)`: the owner or a non-pending gallery member (D3).

### D2: The attachment and who may attach (Open Question 2)

Table `story_attachments` (shape from the Phase 1 frame):

| Column | Notes |
|---|---|
| `story_id` | FK `stories`, `ON DELETE CASCADE`; part of the primary key |
| `media_id` | FK `media`, `ON DELETE CASCADE`; part of the primary key |
| `role` | `source` or `illustration` (check constraint) |
| `position` | Integer, 0-based. Appending takes max + 1 |
| `range` | JSONB, nullable. `{start_ms, end_ms}` or `{page}`, validated by a Pydantic discriminated shape and a check that it is an object |
| `added_by` | FK `users`, `ON DELETE CASCADE`. Always the owner under (a) |
| `created_at` | |

Index on `media_id` for the read rule's attachment lookup. At most 50 per story, enforced in the service.

- **(a) Own media only.** The author may attach only confirmed media they own. A source is always the author's own upload. Nothing anyone attaches can change who sees someone else's photo.
- **(b) Any media the author can read**, where an attachment grants read only when `added_by` is the media's owner. Viewers who cannot otherwise read the item see no trace of it. This needs per-viewer filtering on every list, and a member's photo could appear on another member's story without the owner's knowledge.

**Recommendation: (a).** It covers every Phase 1 flow: captures attach the uploader's own source, and `photo-intake` starts from the member's own photos. (b) can follow if members ask to illustrate a story with someone else's gallery photo. The `added_by` column and the read rule's "attached by the owner" condition stay, so (b) would need no migration.

**Writes.** `app/services/attachments.py`:

- `attach(db, story, media, role, position, range, user_id)` upserts, so attaching an already-attached item updates its role, position or range.
- `detach(...)` removes the attachment.

Both authorize with `require_story_write_access`, which gives 403 for non-authors and 404 for another author's draft. Both note changes (D6) before commit. The services own the transaction. The capture changes call them inside their own transaction.

### D3: Changing media stays with the owner and the gallery

`update_media`, tag and people operations switch from `_check_media_access` to `can_manage_media`. A reader through a story can see the photo and its caption but cannot change them. Deletion stays owner-only. Setting a legacy's profile or background image stays creator or admin, and the image must be in that legacy's gallery, as today.

### D4: Confirmation and integrity

- New column `media.confirmed_at` (nullable timestamptz). The migration sets it to `created_at` for every existing row, because existing rows are shown today and must keep showing (`media-upload-integrity`'s new requirement). New rows start null. Confirm sets it.
- `confirm_upload` adds the declared-size comparison. A mismatch deletes the object, logs `media.upload_size_mismatch` and answers 400, as for an oversize object. The World confirm calls the same function.
- Every list (`list_user_media`, `list_legacy_media`), the snapshot, attaching and `require_media_read` for non-owners require `confirmed_at`. The owner can still see and confirm their own pending row.
- Orphaned unconfirmed rows are not cleaned up here. The sweep runs on `page-to-story`'s `@periodic_job` and is registered by `recording-to-story` as `media.sweep_unfinished`, which removes media past its upload expiry.

### D5: World operations (principle 18)

All are under `/api/world/v1/legacies/{legacy_id}`, use `world_access`, are tagged `world-media`, are marked `x-experimental`, and are generated into the SDK. Writes require `advocate` or above, the same as story creation.

| Operation | Method and path | Behavior |
|---|---|---|
| `createMediaUpload` | `POST /media/uploads` | Body `{filename, content_type, size_bytes, gallery?: boolean = false}`. Validates type and size as `/api/media` does. Creates the media row owned by the caller with a gallery association to this legacy only when `gallery` is true. Returns `{media_id, upload_url, upload_headers, expires_at}` |
| `confirmMediaUpload` | `POST /media/{media_id}/confirm` | Owner only, and the stored upload origin must equal the route legacy. Runs D4. Returns `WorldMedia`. Notes `media.created` when the item is in this legacy's gallery |
| `getMediaContent` | `GET /media/{media_id}/content` | `require_media_read`. The item must be in this legacy's gallery or attached to a story of this legacy (else 404). 307 to a fresh signed URL, `Cache-Control: no-store` |
| `listStoryAttachments` | `GET /stories/{story_id}/attachments` | `require_story_read_access`. The story must be in this legacy. Returns `{attachments: [{media: WorldMedia, role, position, range}]}` filtered by `can_read_media` |
| `getStoryAudience` | `GET /stories/{story_id}/audience` | Author only (403), 404 as for attaching. Optional `visibility` and `legacy_ids` (the caller's own legacies, else 422) preview a change. Returns `{visibility, legacy_ids, draft, captured, public, only_you, audiences: [{legacy_id, legacy_name, via: story_legacy \| link, via_legacy_id, member_count}], files: [{media_id, filename, content_type, role, in_gallery, gallery_audiences}], derived_text: [], audience_version}` from the grants `can_read_story` and `can_read_media` use. `Cache-Control: private, no-store` |
| `attachMedia` | `PUT /stories/{story_id}/attachments/{media_id}` | Body `{role, position?, range?}`. Runs D2. Returns the attachment |
| `detachMedia` | `DELETE /stories/{story_id}/attachments/{media_id}` | Runs D2. Answers 204, and 404 when no such attachment exists |

`WorldMedia` is `{id, owner_id, content_type, filename, size_bytes, caption, date_taken, location, era, in_gallery, content_path, created_at}`. `content_path` is the stable `getMediaContent` path and never a signed URL, so the snapshot's entity tag is unchanged while nothing changes.

`recording-to-story` extends `createMediaUpload` with a `consent` field and a multipart "parts" mode. Its request body is therefore an open object: later fields are additive, and unknown fields are ignored, not rejected.

Persist the originating legacy for every World upload before issuing its upload URL. This field grants no reads. Keep it nullable for older media and clear it on legacy deletion so the owner retains the file. Confirmation of a World upload checks its owner and origin even when called through the older API. Existing uploads without an origin retain their existing confirmation path. C validates the same origin for capture intake. Until it is attached, only its owner sees it, as with any unattached media in "My media" today.

### D6: Snapshot, change log, events and tripwire

- **Snapshot.** Two new queries in `compute_world_view` (nine in all):
  1. Readable media of this legacy, via `readable_media_filters`, restricted to gallery items and items attached to returned stories.
  2. Attachments of the returned stories whose media is in that set.

  An attachment appears only on a story the caller can read, and only when its media is readable. A readable story never lists an attachment to unreadable media. Under D2 (a) that cannot arise. The filter keeps it true under (b).

  `WorldStory` gains `attachments: [{media_id, role, position, range}]`, `WorldView` gains `media: [WorldMedia]`, and `WorldPresent` gains `media`. Media owners join the `users` collection. `build_delta` includes changed media and the media attached to changed stories.
- **Change log.** A migration extends the `ref_type` check constraint and `REF_TYPES` with `media`. `_COLLECTION_OF_REF` maps `media` to `media`, and `ChangedIds` gains `media`.
  - `attach` and `detach` note `story.updated` for the story in each of its legacies, and nothing for the media item. The delta already carries the media attached to a changed story, and `present` drops media that leave the view. Noting `media.updated` too would resend an unchanged gallery photo to members who cannot see the story, which breaks "a change the caller cannot see SHALL NOT alter the caller's sync response" (found in task 7.1).
  - Gallery writes in `services/media.py` note `media.created`, `media.updated` or `media.removed` for each gallery legacy. These cover confirm with a gallery association, metadata, tag and people edits, association with a legacy, and delete.
  - Story deletion and visibility changes need no media note. `present` drops media that leave the view, and the story change already moves the digest.
- **Events.** `on_wake` types `media.created`, `media.updated` and `media.removed` for media in the subscriber's view. Anything else falls to `sync`, as for stories and claims.
- **Tripwire.** `track_media_models` tracks:
  - `StoryAttachment` on add or remove, resolved to the story's legacies.
  - `Media` on change to a field `WorldMedia` carries, or on delete, resolved to its gallery legacies plus the legacies of the stories it is attached to.
  - `MediaLegacy` on add or remove.

  The media and attachment tests opt in. Bulk statements, such as the account deletion path, get direct tests.

### D7: Export (Open Question 3)

- **(a) Stable links now, an archive later.** Each owned media item in the export gains `caption`, `date_taken`, `location`, `era`, `confirmed_at` and `content_url`. That is the absolute `/api/media/{id}/content` URL, which works for the signed-in owner for as long as the account exists. A new `story_attachments` section lists the attachments of the member's own stories. A downloadable archive of the files is a follow-on change (working name `export-archive`) that uses the jobs worker from `page-to-story`.
- **(b) Presigned links in the export.** They look self-contained, but in production they are signed with the task role's temporary credentials and stop working when those expire, within hours. That is worse than (a) and looks more reliable than it is.
- **(c) An archive now.** That needs the jobs worker first, and so would reorder Phase 1.

**Recommendation: (a).** It meets "offer the original files" for a member who still has an account. The archive covers the member who is leaving, and is required before Phase 1 launch.

### D8: Deletion

- **Story.** The `story_attachments` cascade removes the attachments. Media is untouched (`story-attachments` spec).
- **Account.**
  - In the same transaction as deleting the media records, persist each storage key in a cleanup record that survives account deletion. Apply this to individual withdrawals too.
  - Note `media.removed` for each item in its gallery legacies and in the legacies of other members' stories it is attached to. Under D2 (a) there are none of the latter, but the code does not assume it.
  - After commit attempt `StorageAdapter.delete_file`. Acknowledge cleanup after success or confirmed absence. Keep interrupted or failed records available for idempotent retry. F drains pending records on C’s worker.
  - In the versioned bucket this leaves a delete marker, and the noncurrent version expires under the existing 90-day rule.
- **Legacy.** Unchanged. The `media_legacies` cascade removes gallery associations. Stories, attachments and media stay with their owners, and the change log goes with the legacy.

### D9: Web app (Open Questions 4 and 5)

- **SDK.** `sdk/world/attachments.ts` exposes `createMediaUpload`, `confirmMediaUpload`, `listStoryAttachments`, `attachMedia` and `detachMedia`, with test helpers in `sdk/world/testing.ts`. The PUT to the presigned URL is a plain `fetch` in the SDK module, with no credentials. The SDK may name the upload URL it was given, but no `/api/world` path outside the SDK.
- **Hooks.** `features/attachments/`:
  - `useStoryAttachments(legacyId, storyId)` (query key `['world-attachments', storyId]`)
  - `useAddPhotos(legacyId, storyId | ensureStory)`, which uploads, confirms and attaches each selected file in turn, keeping per-file state (`uploading`, `failed`, `done`)
  - `useDetach`
- **Edit page.** Below the editor, an `AttachmentStrip`: thumbnails of attached photos, each with a remove control, and an "Add photos" button opening a file picker (images, several at once).
  - Before the draft exists, adding photos first runs the page's existing create path (`runCreate`), which is the new first-input case in `story-authoring`.
  - Validation reuses `validateFile`.
  - A failed file shows an inline "Couldn't add this photo — Try again" next to its thumbnail, using `role="status"` text as elsewhere (no toaster is mounted).
- **Read page (Open Question 4).**
  - (a) An `AttachedPhotos` row after the body and before `ReactionsRow` and `ResponsesSection`. Choosing a photo opens the existing `Dialog` with the image and its caption. Nothing renders when the list is empty.
  - (b) Under the byline.

  Recommendation (a).
- **Media tab (Open Question 5).**
  - (a) Unchanged: it lists the gallery.
  - (b) Adds a "From stories" section from the snapshot's media.

  Recommendation (a), revisited in `photo-intake`.

### Contract

Seven operations, as in D5, all experimental and additive. Run `just world-openapi` and `just world-sdk`; the `world-contract` CI job enforces both. The developer guide gains a media and attachments section covering upload, the attach flow, the read rule, content addresses and the change kinds.

### Observability

- **Spans:**
  - `authz.can_read_media` (`media_id`, `decision`, `reason`)
  - `world.media.upload` (`legacy_id`, `content_type`, `gallery`)
  - `world.media.confirm` (`legacy_id`, `outcome`)
  - `world.attachments.write` (`legacy_id`, `story_id`, `action` attach|detach, `role`)
  - `world.attachments.list` (`legacy_id`, `count`)
  - `world.story.audience` (`legacy_id`, `story_id`, `audience_count`, `file_count`)
- **Metrics:**
  - `core_api_story_attachments_total{action,role}` (counter)
  - `core_api_media_confirm_rejected_total{reason}` (counter; `oversize`, `size_mismatch`, `missing`)
  - `core_api_media_file_delete_failures_total` (counter)
  - The existing `AUTHZ_DECISIONS` counter, with the new reasons
- **Logs:** `media.attached` and `media.detached` (`story_id`, `media_id`, `user_id`, `role`), `media.access_denied` (`media_id`, `user_id`, `surface`), `media.upload_size_mismatch`, `account.media_files_deleted` (`count`, `failed`), `capture.placement_refused` (`surface`, ids) and `story.audience_changed` (`story_id`, `surface`). File names and captions are never logged.

## Risks / Trade-offs

- [A route still uses an old inline check and leaks media] → The PR that adds `media_access.py` removes `_check_media_access` and every inline `LegacyMember` test in `services/media.py`. A test asserts no other module queries `media_legacies` for access, and a cross-surface test walks the "every surface" requirement for one unreadable item.
- [Changing 403 to 404 for unreadable media breaks a client that keys on 403] → The web app treats both as "not available". The read page's inline images already fail silently. The change is noted in the PR.
- [The read rule's story lookup costs a query per content request] → An inline image or thumbnail request does one indexed `EXISTS` for gallery membership, and only falls through to story checks when that fails. The content route is the hot path, so its duration is watched on staging. If it is slow, the attached-story check moves into one SQL query.
- [Backfilling `confirmed_at` marks old orphaned uploads as confirmed] → They are already listed today, so nothing new appears. `media.sweep_unfinished` (`recording-to-story`) handles new unconfirmed uploads.
- [The snapshot grows for legacies with large galleries] → Two indexed queries. Media rows are small and carry no signed URLs, and 304 still applies. The snapshot duration metric from `world-api-foundation` shows the cost.
- [Account deletion succeeds but a file delete fails] → The failure is logged and counted. The object is unreachable through the API, because no record points to it, and a durable cleanup record survives for retry. The deletion is not rolled back over storage.
- [Two parallel Phase 1 branches both add migrations] → The branch merging second re-points its first revision to the new head (Phase 1 frame).

## Migration Plan

1. Migration: `media.confirmed_at` with backfill, and `story_attachments`. Additive, with a downgrade that drops both.
2. `media_access.py` and the switch of every media route to it, together with the integrity fixes. The behavior change ships alone: 404 for unreadable media, and unconfirmed rows hidden.
3. Attachment service and the World operations, with the regenerated contract. Nothing in the web app calls them yet.
4. Migration extending `ref_type` (its downgrade restores the old constraint after deleting `media` rows from `world_changes`). Then snapshot, sync and events.
5. Export and account deletion.
6. Web: edit page, then read page.

**Rollback:**
- Each web PR reverts on its own.
- Reverting the World operations leaves attachments in the table, unused.
- If access enforcement needs rollback after private uploads exist, disable affected reads until the previous release enforces their grants and five-minute download bound. Preserve origin and pending cleanup records.
- The `ref_type` downgrade drops `media` change rows. Cursors issued since then fall back to a full snapshot (`world-snapshot`), which clients already handle.

## Open Questions

The owner selected (a) for questions 1–5 on 2026-12-05. Future considerations:

- Should `confirmMediaUpload` accept a checksum (`x-amz-checksum-sha256`) so the stored object can be verified, not just sized? This is useful once `recording-to-story` adds large uploads.
- When `photo-intake` adds picking from the gallery, does attaching another member's gallery photo (D2 (b)) become worth its per-viewer filtering?
