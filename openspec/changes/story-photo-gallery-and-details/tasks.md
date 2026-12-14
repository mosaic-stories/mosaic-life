Each group below is one PR (< 400 LOC, not counting regenerated contract files). Routing tags follow [Task routing](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md#task-routing). The change builds on `photo-intake` (merged to `develop` at `8d39b5c`), so every dependency listed is within this change. The proposal's open questions are answered (owner decisions of 2026-12-13: adding and removing by World operations, removal in scope, owner-only descriptions for photos in no gallery, shared details only). **Implementation is on hold by the owner's choice: do not run `/opsx:apply` on this change until the owner says to start.**

## 1. Who may ask for a description (PR 1)
Parallel with: 2, 5, 6.

- [ ] 1.1 [sonnet] In `services/world_media.py`, make `_can_contribute_to_photo` return true for a photo that is in no gallery only for its owner, and keep today's rule (owner, or `advocate` or above in the path legacy or a gallery legacy) once it is in any gallery. `can_describe` and `requestMediaDescription` follow, and an existing description stays readable. Verify with route tests for: the owner of a photo on a story, an advocate of the story's legacy (no `can_describe`, 403 on a direct request), the same advocate after the owner adds the photo to a gallery (allowed), and an admirer. Then run `just validate-backend`

## 2. Removing a photo from a gallery (PR 2)
Parallel with: 1, 5, 6.

- [ ] 2.1 [opus] Add the removal service next to `add_media_legacy_association` in `services/media.py` (design D3). Owner only. Delete the `media_legacies` row. Delete other members' attachments of the photo on stories that no longer have it in a gallery of any of their legacies, keeping the owner's own. Refuse with 409 when the photo is that legacy's profile or background image. Note `media.removed` for the legacy and `story.updated` for each story that lost an attachment, before the commit. Emit the span, metric and logs from the design. Verify with tests that:
  - the photo stays with its owner and on the owner's stories
  - another author's dependent attachment is removed and a story in two legacies whose other gallery holds the photo keeps it
  - a non-owner and a non-member are refused, and a photo not in the gallery is a no-op
  - the profile image case is refused with nothing changed
  - the world tripwire passes and the member's sync shows the photo leaving
  - the legacy `/api/media` gallery list no longer returns it

  Then run `just validate-backend`

## 3. Add and remove in the contract (PR 3)
Depends on: 2.

- [ ] 3.1 [sonnet] Add World `addMediaToGallery` (PUT `…/legacies/{legacy_id}/media/{media_id}/gallery`) and `removeMediaFromGallery` (DELETE, same path), owner only, idempotent, both answering `WorldMediaDetail`. Reuse the add service so there is one rule for who may add, and 409 while the photo is still being prepared. Add `gallery: {in_gallery, can_add_to: [{legacy_id, name}], can_remove}` to `getMedia`, owner only: `can_add_to` lists the legacies of the photo's stories where the owner is a non-pending member and which do not already hold it. Verify with route tests for the owner, another member, the story's author when not the owner, an admirer and a non-member, then run `just validate-backend`
- [ ] 3.2 [haiku] Run `just world-openapi` and `just world-sdk`, add SDK wrappers and tests in `apps/web/src/sdk/world/` (follow `mediaDetails.ts`), and update `worldMediaDetailFixture` in `testing.ts`. Verify the contract has no drift, then run `just validate-backend` and `just validate-frontend`

## 4. Review the words
Depends on: nothing. Gates 7.1.

- [ ] 4.1 [owner] Review the confirmation text in design D7 ("Everyone who belongs to {legacy} will be able to see this photo. They may also be invited to tell its story."), the removal confirmation, and the viewer's control labels

## 5. Web: shared photo facts (PR 4)
Parallel with: 1, 2.

- [ ] 5.1 [sonnet] Split caption, date and place display and editing out of `MediaDetailPanel` into `features/media/components/PhotoFacts.tsx`, shared by the gallery panel and the story viewer. It edits through the World `updateMediaDetails` (the gallery panel stops using `PUT /api/media/{id}` for these fields) and shows read-only text when the caller may not edit. Verify that the existing `MediaDetailPanel` tests pass unchanged apart from the moved parts, add tests for the editable and read-only states, then run `just validate-frontend`

## 6. Web: the story's photo viewer (PR 5)
Depends on: 3.2, 5.

- [ ] 6.1 [sonnet] Replace the dialog in `features/attachments/components/AttachedPhotos.tsx` with a `StoryPhotoViewer` built from `useMediaDetail`, `PhotoFacts` and the `PhotoIntake` sections: the photo larger, caption, date and place, "Preparing" and the suggestions for the uploader only, "Described automatically" with "Describe this photo" and "Remove" (hidden when `can_describe` is false), next and previous among the story's photos, and close. Use the story's own legacy for `getMedia`. Offer no tag, people, profile or delete tools. Verify with component tests for the owner, an advocate (no describe control), another reader, an admirer, the waiting state and a photo that fails to load, add a Playwright scenario opening a story photo with mocked routes, then run `just validate-frontend`

## 7. Web: add to and remove from a gallery (PR 6)
Depends on: 3.2, 4.1, 6.

- [ ] 7.1 [sonnet] In `StoryPhotoViewer` and the gallery panel, show "Add to gallery" when `gallery.can_add_to` is not empty (a list by legacy name when there are several) and "Remove from gallery" when `gallery.can_remove`, each behind a confirmation using the approved words and naming the legacy. Call `addMediaToGallery` and `removeMediaFromGallery`, then refresh `getMedia`, the gallery list and the story's attachments. Show a calm message for the profile-image and still-preparing refusals. Verify with component tests for one legacy, several, declining, success, each refusal and a non-owner (no control), add a Playwright scenario adding a story photo to a gallery and seeing it there, then run `just validate-frontend`

## 8. Docs (PR 7)
Depends on: 3, 6, 7.

- [ ] 8.1 [haiku] Add to the photos section of `apps/docs/docs/developer-guide/world-api.md`: `addMediaToGallery`, `removeMediaFromGallery`, the `gallery` field of `getMedia`, the owner-only description rule for photos in no gallery, and what removal does to other members' attachments. Verify that `just docs-build` succeeds, then restore the generated files under `apps/docs/site/` with `git checkout`

## 9. Verification and archive
Depends on: 1–8.

- [ ] 9.1 [main] In the compose stack, as the owner of a story with a photo added in the editor, open the photo from the story and record: the details, the preparing state, the suggestions (uploader only), and that no tag or profile tools show. Ask for a description and record the text, its label, the ledger row and the alt text
- [ ] 9.2 [main] As an advocate who is not the owner, open the same photo and record that no description or gallery control is offered, and that a direct request is refused. Then, as the owner, add the photo to a gallery and record that the advocate can now ask
- [ ] 9.3 [main] As the owner, add the photo to a gallery and record the confirmation, that members see it appear after a sync, and that a story reader who is not in that legacy sees nothing about the gallery. Remove it and record that it leaves the gallery but stays on the story, that another author's dependent attachment goes, and that a profile image is refused
- [ ] 9.4 [owner] Ask someone who rarely uses a computer to find "Add to gallery" from a story, say who will see the photo before agreeing, and find a photo's description from the story. Record where they needed help
- [ ] 9.5 [main] Staging: repeat 9.1 to 9.3 on a real story photo and record what was observed
- [ ] 9.6 [main] Archive the change with `/opsx:archive` after the last PR merges, and fold its requirements into `photo-intake`'s archived specs if they overlap
