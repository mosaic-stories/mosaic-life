## Why

A photo or a recording can only sit beside a story today as an image pasted into its body. There is no link from a story to the media it came from or that illustrates it. Every capture change in Phase 1 needs that link: a photographed letter, a recording and a photo all become a story draft with the original kept beside it ([design](../../../docs/design/2026-12-capture-and-circles/design.md#capture), principle 12). The link also exposes a gap in today's media access. Any member of a legacy can open any media associated with it, so a recording attached to an author-only draft would be open to the whole legacy (principle 11, design risk 2).

This change is row 1 of Phase 1 and has no AI in it. It is change A in the [Phase 1 planning frame](../../../docs/design/2026-12-capture-and-circles/phase-1-plan.md), which owns the shared names it introduces.

## What Changes

New captures start visible only to the author. Before sharing with a named legacy, show every effective legacy audience, including active link grants, the files and derived text being shared, and any existing gallery audience. Public publishing of new captures is deferred. New file reads lose access immediately when the last grant is withdrawn. A previously issued download URL expires within five minutes of issuance.

- **Attachments.** A story gains an ordered list of attached media. Each attachment has a role: `source` (the story came from it) or `illustration` (it shows something the story tells). An attachment can carry an optional range (seconds of audio or one page of several), so that one long recording can later back several stories. Nothing in this change fills the range. Only the story's author attaches and detaches, and only media they own (Open Question 2).
- **One media read rule.** A media item is readable by its owner, by members of a legacy whose gallery holds it, and by anyone who can read a story its owner attached it to. Media that is uploaded for a story is not added to any gallery, so it is never more visible than the stories it is attached to (Open Question 1). One function and one bulk filter decide this for every surface: detail, content, lists, the World API and story pages. Editing captions, tags and people stays with the owner and gallery members. Reading a media item through a story grants no edit.
- **Fixes on the way.** Media access no longer fails for a member of two or more associated legacies. That bug appears in three places today. Confirming an upload now also checks the stored size against the declared size, as `media-upload-integrity` already requires. An upload that was never confirmed can no longer be attached and is no longer listed.
- **World API.** New experimental operations: upload a media item (presign and confirm), attach and detach it on a story, list a story's attachments, preview who a story and its files would reach, and fetch a media item's content. A client that is not a browser can attach a photo with these alone (principle 18). The web app's new attach surfaces use them through the SDK. The existing `/api/media` routes keep serving the gallery.
- **Snapshot and change log.** The snapshot gains a `media` collection and each story summary gains its attachments, both filtered by the media rule. Media writes note changes under a new `media` reference type, and attach and detach note `story.updated`. The event stream gains `media.created`, `media.updated` and `media.removed`, sent only to subscribers who can see the item.
- **Export.** The export lists each story's attachments and the full metadata of the member's own media. It also offers the original files, not only their metadata (Open Question 3).
- **Deletion.** Deleting a story removes its attachments and leaves each media item with its owner. Deleting an account removes the account's files from storage. Today the rows go and the files stay. Legacy deletion is unchanged: stories and media outlive it with their owners.
- **Web app.** The edit page gets "Add photos", which uploads, attaches as `illustration` and shows a row of attached photos that the author can remove. The read page shows a story's attached photos (Open Question 4). Adding a photo to a new story counts as its first input, so the draft is created then.

## Capabilities

### New Capabilities

- `story-attachments`: the link between a story and media. Roles, range, order and limits, who may attach what, the World operations that attach, detach and list, how attachments appear on the read and edit pages, and what story deletion does to them.
- `media-access`: who may read a media item and who may change its details, the same decision on every surface, and how a member's files leave with their account and appear in their export.

### Modified Capabilities

- `media-upload-integrity`: confirmation rejects a stored size that differs from the declared size, and an unconfirmed upload cannot be attached or listed.
- `world-snapshot`: the snapshot carries media and attachments, filtered by the media rule, and they sync and stay silent about hidden changes like everything else.
- `world-events`: media events, and only for subscribers who can see the item.
- `story-authoring`: the edit surface includes attached photos, and adding a photo is a first input.
- `story-reading`: the reading page shows attached photos.

`story-access` is not modified. Who may read or edit a story does not change. The media rule reads it.

## Impact

- **Backend.**
  - Add `story_attachments`, upload origin on media, confirmation time and durable storage cleanup records.
  - The `world_changes.ref_type` check constraint gains `media`.
  - New `app/services/media_access.py` (`can_read_media`, `can_manage_media`, `readable_media_filters`) and `app/services/attachments.py`.
  - `services/media.py`: every access check moves to the new module, `_check_media_access` and the three `scalar_one_or_none` membership checks go, and `confirm_upload` adds the declared-size check.
  - New `app/routes/world_media.py`.
  - Changes in `services/world_snapshot.py`, `services/world_events.py` and `schemas/world.py`.
  - Export and account deletion in `services/settings.py`.
  - Tripwire coverage in `tests/world_tripwire.py`.
- **Contract.** New operations in `contracts/world-v1.openapi.json`. Additive changes to `WorldStory`, `WorldView`, `WorldPresent` and `WorldSnapshot`. Types regenerated in `apps/web/src/sdk/world/schema.d.ts`. All additive and experimental.
- **Web.**
  - A new `features/attachments/` module with upload and attach hooks over the SDK, an attachment strip for the edit page and a photo row for the read page.
  - Changes to `StoryEditPage.tsx` and `StoryViewer.tsx`, and a new `sdk/world/attachments.ts`.
  - No CSP change: `img-src` and `connect-src` already allow `blob:` and the bucket.
- **Docs.** A media and attachments section in `apps/docs/docs/developer-guide/world-api.md`.
- **Cost.** No new infrastructure or model spend. The snapshot grows from seven queries to nine.

## Non-goals

- Audio and other non-image media. `recording-to-story` adds audio types, the higher size cap and resumable upload. The roles and the range already allow for them.
- Captures, derived text, jobs and drafts made on the server. That is `page-to-story`.
- Picking photos already in a gallery to attach, bulk selection, and reading a photo's date and place. That is `photo-intake`, which reuses the attach operation here.
- Reordering attachments on the web. The API takes a position. The web appends.
- Filling an attachment's range, and splitting one recording across stories.
- Listing photos attached to stories in a legacy's Media tab (Open Question 5).
- Attachments in story versions. Versions keep snapshotting title and content only. An attachment is story state, like visibility.
- The offline archive ships in `export-archive` after the jobs worker, within the Phase 1 launch scope.
- Moving inline body images to attachments. `photo-intake` owns that: a backfill, then a sync on save, both as `illustration` attachments. Until then, inline images keep working under the new read rule.

## Open Questions

Owner decisions recorded 2026-12-05. Questions 1–5 select (a) throughout. The interim export links give way to an offline archive before launch. The owner also selected private capture sharing and the five-minute download bound above. The alternatives below document the choices.

1. **How is a media item's visibility decided when it is in a gallery and also attached to stories?** (design D1)
   - (a) **Union.** The owner, members of a legacy whose gallery holds it, or readers of a story its owner attached it to. Attaching never adds media to a gallery, so media uploaded for a story is visible only through its stories.
   - (b) **Strict.** Once attached, media is readable only through its stories, plus its owner, even if it is in a gallery.
   - (c) **An explicit scope per item** (`gallery` or `story`) that the owner sets.

   Recommendation: **(a)**.
2. **Whose media can an author attach?** (design D2)
   - (a) Only media they own.
   - (b) Any media they can read, where an attachment grants read only when the media's owner made it.

   Recommendation: **(a)**.
3. **How does the export offer the original files?** (design D7)
   - (a) A stable content link per file in the export now. A downloadable archive follows as its own change once `page-to-story` has a jobs table.
   - (b) Presigned links in the export. They stop working within hours, because the task role's credentials rotate.
   - (c) Wait for jobs and ship the archive in this change.

   Recommendation: **(a)**.
4. **Where do attached photos appear on the reading page?** (design D9)
   - (a) A quiet row after the body, before reactions and responses.
   - (b) Under the byline, before the body.

   Recommendation: **(a)**. The story leads and the photos follow, as in a scrapbook page.
5. **Should a legacy's Media tab also list photos attached to stories the viewer can read?** (design D9)
   - (a) No. The gallery stays what members put in it.
   - (b) Yes, in a "From stories" section.

   Recommendation: **(a)**. Revisit with `photo-intake`.
