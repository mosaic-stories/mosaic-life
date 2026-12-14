## Context

Checked against `develop` at `8d39b5c` on 2026-12-13. Paths are under `services/core-api/app/` or `apps/web/src/`. The owner's staging check showed the gap: a photo added in the story editor appears only at the foot of the story, in a viewer with no details. Motivation and questions are in the [proposal](./proposal.md).

- **Photos on a story are outside the gallery by rule.** `story-attachments` states that attaching never adds a photo to a gallery. The story editor uploads without `gallery: true`, so the photo has `media_legacies` rows for no legacy.
- **Gallery membership today.**
  - `POST /api/media/{id}/legacy-associations` (`routes/media.py:247`, `services/media.py add_media_legacy_association`) is owner only, needs the owner to be a non-pending member, refuses capture sources (`ensure_gallery_allowed`) and notes `media.created` (or `media.updated` for an existing row) for that legacy. The web has `addMediaLegacyAssociation` in `features/media/hooks/useMedia.ts`, which no screen uses for this.
  - There is no way to take a photo out of a gallery. Only deleting the photo exists, which removes it everywhere.
- **The story's photo viewer** is `features/attachments/components/AttachedPhotos.tsx`: thumbnails and a plain `Dialog` showing the image and caption. It reads `WorldAttachmentWithMedia`. It has no details, no editing and no description.
- **The gallery panel** is `features/media/components/MediaDetailPanel.tsx` (about 680 lines), built on the older `MediaItem` shape and the `/api/media` update route. It carries gallery-only tools: tags, people, set as profile or background image, favourites, delete. The photo-intake parts (`PhotoIntake.tsx`: suggestions, preparing, description) are already separate and read through the World `getMedia`.
- **What the backend already does for a story photo.** The World `getMedia`, `updateMediaDetails` and description operations work through any legacy a photo belongs to, and `in_legacy_scope` (`services/world_media.py:219`) counts a photo attached to a story of that legacy that the caller can read. So the overlay can call them today. Two rules need attention:
  - `updateMediaDetails` edits follow `require_media_manage`: the owner or a gallery member, so for a photo in no gallery it is the owner only.
  - `_can_contribute_to_photo` (`world_media.py:413`) lets the owner or anyone who `can_review` in the path legacy ask for a description. For a photo in no gallery that means any advocate of the story's legacy.
- **Reading through a story.** `can_read_media` lets readers of a story open its owner-made attachments, so a description requested by anyone is readable by all of those readers.
- **Photo questions.** `photo_untold` fires for a gallery photo that is attached to no story the caller can read. A photo on a story some members cannot read still fires for them (photo-intake D8).

## Goals / Non-Goals

**Goals:**

- A photo added through a story can get the same details, suggestions and description as a gallery photo.
- Gallery membership is the owner's explicit, reversible choice, with who will see the photo said plainly.
- AI processing of a photo happens only when its owner chose it, or when it is already in a shared gallery.

**Non-Goals:** as in the proposal.

## Decisions

Each decision that changes a contract or an audience gives options and a recommendation, for the owner to choose.

### D1: Where "Add to gallery" goes (Q1)

- **(a) Each legacy the story is in where the owner is a non-pending member** (recommended). One button when there is one such legacy, a short list when there are several. The choice names the legacy by name.
- **(b) Only the legacy the viewer opened the story from.** Simpler, but the owner of a story in two legacies must go to the other legacy's page, and the photo may have been shown to a reader who reached the story through a link and cannot add to that legacy at all.
- The control appears only to the photo's owner, never to the story's author when they are different people, and never for a capture source (the existing `ensure_gallery_allowed` rule).
- It appears in the story viewer and, for a photo not in the viewed gallery, in the details view.

### D2: The contract for adding and removing (Q2)

- **(a) New World operations** (recommended), under `/api/world/v1/legacies/{legacy_id}/media/{media_id}/gallery`: `addMediaToGallery` (PUT) and `removeMediaFromGallery` (DELETE). Both owner only, both idempotent. The web then uses one contract for photos, and `getMedia` can say what is possible.
- **(b) Reuse `legacy-associations` for add and add only remove in the older API.** Less new surface, but the web would use two APIs for one control, and the older response shape does not carry what the viewer needs afterwards.
- Both operations call the same service code as today's association route for the add, so there is one rule for who may add.
- `getMedia` gains `gallery: { in_gallery: boolean, can_add_to: [{legacy_id, name}], can_remove: boolean }`, owner only, so the viewer needs no second call and the web never guesses.

### D3: Removing from a gallery (Q3)

- **(a) In scope** (recommended). Adding is a choice the owner made about who sees the photo. They must be able to unmake it.
- **(b) Not now.** Smaller, but then "Add to gallery" is permanent except by deleting the photo and every use of it. A grief-sensitive product should not ship that.
- What removal does:
  - Deletes the `media_legacies` row for that legacy. The photo stays with its owner and on every story it is attached to.
  - Deletes other members' attachments of the photo on stories that no longer have the photo in any gallery of their legacies (`photo-intake` D7: those authors could attach it only because it was in a gallery of the story's legacies). A story in two legacies whose other gallery still holds the photo keeps the attachment. The owner's own attachments stay.
  - Notes `media.removed` for the legacy so sync drops it from the gallery, and `story.updated` for stories that lost an attachment.
  - Does not remove tags and people tags made in that legacy (they belong to the legacy, not to the story), and does not touch other legacies' galleries.
  - Is refused with 409 when the photo is the legacy's profile or background image, naming what to change first.
- Adding stays blocked for a photo whose preparation has not finished (409), because a gallery shows only prepared photos.

### D4: Who may ask for a description of a photo in no gallery (Q4)

- **(a) Owner only** (recommended). A description sends the image to the AI provider and is then readable by everyone who reads the story. For a photo in no gallery, the owner is the only person who has chosen to share it with the legacy's readers in that way. Once the photo is in a gallery the `photo-intake` D6 rule applies (owner, or advocate or above in a gallery legacy).
- **(b) Owner and advocates of the story's legacy, as today.** Keeps one rule, but an advocate can cause someone else's photo to be processed and described to all the story's readers.
- Change: `_can_contribute_to_photo` returns true for a photo in no gallery only for the owner. `can_describe` follows.
- A description already written stays and stays readable by anyone who can read the photo. Removing it: the requester or the owner, unchanged.

### D5: The story photo viewer (Q5)

- **(a) Shared details, gallery tools stay in the gallery** (recommended). The viewer shows the image with:
  - caption, date and place (editable by the owner, read-only for others)
  - "Preparing" or "We couldn't prepare this photo" and the suggestions, owner only
  - "Described automatically", "Describe this photo" and "Remove" by D4
  - "Add to gallery" or "Remove from gallery" by D1 to D3
  - previous and next through the story's photos
- **(b) The whole gallery panel.** One component, but tags, people, profile-image and favourites need a legacy gallery and `/api/media` routes, so most of them would be disabled or hidden anyway.
- **(c) A new smaller panel.** Duplicates caption editing and the intake sections.
- Implementation:
  - Split the caption, date and location editing out of `MediaDetailPanel` into a `PhotoFacts` component. It talks to the World `updateMediaDetails` rather than `/api/media`, so the gallery panel and the story viewer share one editing path. The gallery panel keeps its tag, people and profile tools.
  - `AttachedPhotos` renders a `StoryPhotoViewer` using `useMediaDetail`, `PhotoFacts` and the existing `PhotoIntake` sections.
  - The viewer uses the legacy the story was opened in for the `getMedia` path. A reader who reached the story through a link uses the story's own legacy, as `listStoryAttachments` already does.

### D6: Hold-back, suggestions and readers (unchanged rules, made visible)

- Photos on stories are prepared by the same `photo.details` job. A photo still held back is shown to its owner only, so the viewer shows "Preparing" and no one else sees the photo on the story yet.
- Suggestions stay uploader only. The date and place the uploader chooses to use are written into the photo's caption fields, so they then show to everyone who can read the photo.
- A reader sees the image, caption, date, place and any description, with no controls other than close and next.

### D7: What the owner is told before adding (Q6, Q7)

- A confirmation names the legacy: "Everyone who belongs to {legacy} will be able to see this photo. They may also be invited to tell its story." with "Add to gallery" and "Not now". The words are `[owner]` reviewed.
- The preview of who can read a story (`compute_story_audience`) already names the galleries that hold a photo, so it updates by itself after the add.
- `photo_untold` is unchanged (Q7). A photo in a gallery and on a story some members cannot read still fires for them, and the confirmation says so in plain words rather than hiding it.

### Observability

- **Spans.** `media.gallery_add` and `media.gallery_remove` (`media_id`, `legacy_id`, `attachments_removed` for removal).
- **Metrics.** `core_api_media_gallery_changes_total{op=add|remove}`.
- **Logs.** `media.gallery_added` and `media.gallery_removed` with `media_id`, `legacy_id`, `user_id`, and counts only. No captions or descriptions.

## Planning checks

- **Audience and withdrawal.**
  - Adding makes the photo visible to every non-pending member of the legacy. The owner confirms first.
  - Removal takes it back out of that gallery at once. Readers of a story keep seeing it on that story, because the story's own attachment still grants read through the owner.
  - A description of a photo in no gallery is requested only by its owner. A description cannot be seen by anyone who cannot read the photo.
- **Departure.** The export lists the photos and their gallery membership as now. Removal is the withdrawal path.
- **Usability.** A member who rarely uses a computer should be able to find "Add to gallery" and see who it shares with before agreeing, and find the photo's description from a story. This is tested with the same person as `photo-intake` 14.10.
- **Scale.** One extra `getMedia` per opened photo. Removal deletes at most the attachments of one photo in one legacy.

## Risks / Trade-offs

- **[Owner adds a photo from a private story and exposes more than the story]** → The confirmation names the legacy and says all its members can see the photo. Removal is available.
- **[Removal deletes another author's attachment]** → Only attachments that depended on the gallery are removed, and each affected story is noted as updated. The author sees the photo gone from their story. This follows `photo-intake` D7 and is stated in the confirmation to remove.
- **[Splitting `MediaDetailPanel` breaks the gallery panel]** → The gallery panel keeps its tests and gains tests for the shared parts. The split is its own task and PR.
- **[Owner-only descriptions for photos in no gallery surprise an advocate]** → The description control is simply absent for them, and appears once the photo is in a gallery.
- **[Two APIs update a photo's caption]** → The gallery panel moves to the World operation, so only one path remains.

## Migration Plan

1. The remove operation, the add and remove World operations and the description rule change. No schema change.
2. `getMedia` gains `gallery`. Contract and SDK regenerated.
3. Web: split out `PhotoFacts`, then the story viewer, then the add and remove controls.
4. Docs.

**Rollback.** Reverting the web leaves the old viewer. Reverting the description rule restores advocate requests. Photos added to galleries stay there, and can be removed by deleting the photo.

## Open Questions

None beyond the seven in the proposal. Deferred: a gallery picker in the story editor, and adding a photo to a gallery when it is uploaded from a story.
