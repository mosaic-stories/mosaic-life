## Status

Proposed on 2026-12-13 and approved the same day: the owner accepted the recommended option for every open question (see [Owner decisions](#owner-decisions)). **Implementation is on hold.** The owner does not want it started yet, and `photo-intake` still has open verification tasks (14.x). One review gate remains for apply: task 4.1, the owner's review of the confirmation and control wording. Written against the code in `develop` at `8d39b5c` (the `photo-intake` change, pushed and deployed to staging).

## Why

A photo added inside the story editor is attached to that story only. `story-attachments` says attaching never adds a photo to a gallery, so it never reaches the details panel, the description, or a photo question. On staging the author saw the photo only at the foot of the story, in a viewer with nothing but an [x]. People who add a photo while writing should not miss what the gallery gives, and gallery membership should stay their choice. This is the follow-up raised after the first look at `photo-intake` on staging; its requirements are in [photo-intake](../photo-intake/proposal.md) (D6 descriptions, D7 attaching gallery photos).

## What Changes

- **Add to gallery.** The owner of a photo on a story can place it in the gallery of a legacy they belong to, from the story's photo viewer and the photo's details. It is explicit and asks first, saying who will see it. Nothing is added by attaching.
- **Take it back out.** The owner can remove a photo from a gallery without deleting it. It stays on its stories and with its owner. Other members' attachments of it in that legacy go with it, as `photo-intake` D7 anticipated. Today only deleting exists, so opting in would otherwise be a one-way door.
- **The story's photo viewer opens the details.** Choosing a photo on a story shows the same details as the gallery panel: caption, date, place, "Preparing", the uploader's suggestions, and "Described automatically". Gallery-only tools (tags, people, profile image, favourites) stay in the gallery.
- **Descriptions for photos not in a gallery.** A photo in no gallery can be described only when its owner asks. Today's rule lets any advocate of the story's legacy ask, which would send someone's photo to the AI provider and show the result to every reader of the story without the owner choosing it. Once a photo is in a gallery, the `photo-intake` rule applies.
- **Readers see, never edit.** A member who reads the story sees the photo and any description. Only the owner sees suggestions and can edit details.

## Capabilities

### New Capabilities

- `gallery-membership`: adding a photo the member owns to a legacy's gallery, taking it out again, the confirmation and who can see the photo afterwards, and what removal does to other members' attachments and to photo questions.
- `story-photo-details`: the photo viewer on a story showing the shared details, who sees which parts, and who may ask for a description of a photo that is in no gallery.

### Modified Capabilities

None as deltas. `photo-intake` is not archived yet, so its requirements are not in `openspec/specs/`. The two new capabilities state the rules that differ from it as their own requirements, and the owner-only description rule overrides D6's "advocate or above" for photos in no gallery. Fold the overlap after `photo-intake` is archived.

## Impact

- **Backend.**
  - A remove-from-gallery operation and service, mirroring `add_media_legacy_association` (owner only, notes `media.updated`/`media.deleted` for the legacy, removes other members' attachments of the photo in that legacy).
  - Add and remove as World operations (design Q2).
  - The description request rule: owner only for a photo in no gallery (`_can_contribute_to_photo` in `services/world_media.py`).
  - `getMedia` gains what the viewer needs to know: whether the photo is in a gallery, and which of the caller's legacies it could be added to.
- **Web.**
  - `AttachedPhotos` opens a shared details view instead of a bare dialog.
  - The caption/date/location editing in `MediaDetailPanel` is split out so both places use it, along with `PhotoIntake`.
  - An "Add to gallery" control with a confirmation, and "Remove from gallery" in the gallery panel.
- **Contract.** Two new experimental World operations and a field on `getMedia`; the contract and SDK are regenerated.
- **Cost and AI.** None new. The same description job, rate limit and model.
- **Docs.** The photos section of the world-api guide.

## Non-goals

- Adding a photo to a gallery automatically, by default or at upload time from the story editor.
- Letting anyone but the owner add a photo to a gallery or remove it.
- A gallery picker in the story editor (still its own change).
- Describing photos automatically, or describing for other members without the owner's request.
- Tags, people and "set as profile image" on a photo that is not in a gallery.
- Changing who can read a photo through a story, or the `photo_untold` rule itself.
- Videos and recordings.

## Open Questions

None block apply. The words of the confirmation (question 6) are reviewed in task 4.1, as `photo-intake` 8.1 reviewed its question copy.

## Owner decisions

On 2026-12-13 the owner chose the recommended option for questions 1 to 5 and 7, and accepted the draft confirmation as the starting text for question 6. Options and reasoning are in design.md.

1. **Which gallery "Add to gallery" targets** (design D1). **(a) Each legacy the story is in where the owner is a non-pending member**, chosen by name. Not chosen: (b) only the legacy the viewer opened.
2. **Which API** (design D2). **(a) New World operations** `addMediaToGallery` and `removeMediaFromGallery`. Not chosen: (b) reuse the older `legacy-associations` route for add.
3. **Removal from a gallery** (design D3). **(a) In scope.** Not chosen: (b) not now.
4. **Descriptions for a photo in no gallery** (design D4). **(a) Owner only.** Not chosen: (b) owner and advocates of the story's legacy, as today.
5. **How much of the gallery panel a story photo gets** (design D5). **(a) Shared details only**, with tags, people and profile image staying in the gallery. Not chosen: (b) the whole panel; (c) a new, smaller panel.
6. **The confirmation's words** (design D7). The draft stands as the starting text. The owner reviews the final wording in task 4.1.
7. **Photo questions after adding** (design D7). **Leave the rule alone** and say so in the confirmation.
