Each group below lands as one PR (< 400 LOC) with its own tests. Routing tags follow [Task routing](../../../docs/developer/SPEC-DRIVEN-WORKFLOW.md#task-routing). Owner selections are recorded in the proposal, including scoped discovery with opt-in.

## 1. Data model (PR 1)
Depends on: approval. Parallel with: none. This group re-points `down_revision` if `story-attachments` merges first, and lists both `media` and `person` in the ref-type constraint.

- [x] 1.1 [sonnet] Add the columns, `story_teller_declines` and the `person` ref type from the design's data-model table. Update the `Person`, `Story` and `WorldChange` models and register the new model. Write one Alembic revision. Verify that `uv run alembic upgrade head`, `downgrade -1` and `upgrade head` round-trip on the compose database, then run `just validate-backend`

## 2. Close the person directory (PR 2)
Depends on: 1. Parallel with: 3.

- [x] 2.1 [opus] Scope `find_match_candidates`, `legacy_count`, related legacy listings and `create_legacy` to discoverable subject associations (D5). Hidden identifiers must behave like unknown identifiers. Drop `search_name` from the `person.match_candidates` log. Set `created_by_user_id` when `tag_person` creates a person. Verify with tests: a teller-only person, a photo-tag-only person and a subject (matched); legacy creation with each kind of id. Then run `just validate-backend`
- [x] 2.2 [opus] Add `visible_people(db, caller, legacy_id)` in `services/teller.py` (design D5) and switch `search_persons` to it. Verify with tests that a teller of another member's `personal` story or draft is excluded, that a teller of a readable `private` story is included, that a caller's own created record is included, and that admirers get members and the subject but no one else through `search_persons`. Then run `just validate-backend`

- [x] 2.3 [opus] Implement the manager-only discovery control over the default-off flag from group 1. Test defaults on migrated and new legacies, unauthorized updates, revoke after opt-in, direct-ID use and a subject shared by visible and hidden legacies. Verify the settings copy and actual results with two accounts.

## 3. Teller service and story fields (PR 3)
Depends on: 1. Parallel with: 2 (2.2 must merge before 3.2).

- [x] 3.1 [opus] Implement `resolve_teller` and the display-name resolver in `services/teller.py` (design D4, D7, D8). It handles the five choice kinds, validates against `visible_people` and declines, gets or creates a member's linked person, enforces the confirmation rule and clears it on change. Verify with unit tests for each kind, each refusal (non-member, invisible person, declined member, missing confirmation) and a subject without an account requiring confirmation
- [x] 3.2 [sonnet] Add `teller` to `StoryCreate`/`StoryUpdate` (omitted means unchanged) and to `StorySummary`/`StoryDetail`, with `confirmation` only for the author. Call `resolve_teller` from story create and update. Load tellers for lists without N+1 queries (one extra query per list). Verify with route tests for create, update, clear, a non-author update refused, and a list of 20 stories issuing a fixed number of queries. Then run `just validate-backend`
- [x] 3.3 [opus] Note teller changes with `note_story_fanout(..., "story.updated")` and add `teller_person_id` to the tripwire's tracked `Story` columns. Verify with the tripwire tests that a teller change without a note fails, and that create, update and clear pass. Then run `just validate-backend`

## 4. Notice and removal (PR 4)
Depends on: 3.

- [x] 4.1 [opus] Add `DELETE /api/stories/{story_id}/teller`: named member only, read access required (404 for drafts as in `story-access`). It clears the teller, records the decline, notifies the author and notes the change (design D3). Verify with tests for the named member, the author (refused, since the author edits through update), another member (403) and an unreadable story. Also check that `story-access` "Write access is never inferred from read access" still holds
- [x] 4.2 [sonnet] Send `story_teller_named` once, from story writes and membership or link grant changes, when the named member can read the story after the save. Deduplicate per story, member and type. Verify with tests for publish-later, visibility-change, concurrent grant and save delivering just once, a second save that sends no second notice, and a `personal` story that sends none. Then run `just validate-backend`

- [ ] 4.3 [sonnet] Extend the existing public privacy contact and teller help with byline, redaction and withdrawal choices. Document the private verification and response workflow for support. Verify in a signed-out browser that the contact is reachable and does not require a story link or login.

## 5. Snapshot and people read (PR 5)
Depends on: 3. Parallel with: 4, 6.

- [x] 5.1 [opus] Add `teller_person_id` to `WorldStory`, `people` to `WorldView`/`WorldPresent` and `build_delta`, and the `person` mapping in `_COLLECTION_OF_REF` (design D9). Keep the fixed query count: one added query. Verify with snapshot and sync tests: a teller of a readable story is present; a teller only on another's `personal` story is absent, as are any cursor or ETag changes when such a teller changes; and sync equals a full read after a teller change
- [x] 5.2 [opus] Add `listPeople` (`GET /api/world/v1/legacies/{legacy_id}/people`, `x-experimental`, tag `world-people`) over `visible_people`, with an empty list below `advocate`. Add the `world.people.read` span. Verify with route tests for advocate, admirer, non-member (403) and an unknown legacy (403)
- [x] 5.3 [haiku] Run `just world-openapi` and `just world-sdk`, commit the regenerated `contracts/world-v1.openapi.json` and `apps/web/src/sdk/world/schema.d.ts`, and add `listPeople` to `apps/web/src/sdk/world/index.ts`. Verify that the `world-contract` check passes locally, then run `just validate-backend` and `just validate-frontend`

## 6. Export, renaming and removal of person records (PR 6)
Depends on: 3. Parallel with: 4, 5.

- [x] 6.1 [opus] Add `remove_unused_person` (design D6) and call it from story delete, teller change, teller removal, photo untag and media delete. Verify with one test per use, each showing the record kept while any use remains and removed with the last
- [x] 6.2 [opus] On account deletion, delete the member's linked person (or unlink it if it is a legacy's subject) and note `story.updated` for affected stories before the commit. Verify with tests for a member named on another's story, and for a member who is a subject
- [x] 6.3 [sonnet] Add `PATCH /api/persons/{person_id}` for renaming (creator only, 409 when others use the record, refused for subjects and linked records) and note `person.updated` per legacy. Add teller and confirmation to exported stories and a `people` section of created records. Verify with route and export tests, then run `just validate-backend`

## 7. Web: one byline (PR 7)
Depends on: 3 (types). Parallel with: 4, 5, 6.

- [x] 7.1 [sonnet] Add `teller` to the `StorySummary`/`StoryDetail` types and a shared `StoryByline` component that renders "Told by {teller} · added by {author}", or the author alone, using `UserLink` for members. Replace the author display in `StoryCard`, `StoryCardList`, `RecentStoriesList`, `RecentlyViewedSection` (and `EnrichedRecentItem` if it carries stories) and `StoryViewHeader`. Verify with component tests for each case and a test that no card renders the author separately, then run `just validate-frontend`

## 8. Web: "Told by" on the edit page (PR 8)
Depends on: 5, 7.

- [x] 8.1 [sonnet] Add a "Told by" control to `StoryEditPage` under the visibility pills. It reads "Told by you", and its menu lists the subject, members and people from `listPeople`, plus "Someone else…". "Someone else…" opens a small dialog with a name field and the two confirmation choices. The teller saves through the existing serialized autosave. A new story's first-input create includes the teller if one was chosen. Verify with component tests for each choice, the confirmation being required, and no write on opening the menu. Then run `just validate-frontend`
- [ ] 8.2 [owner] Review the copy for "Told by", "Someone else…", the two confirmation lines, the notification text and "Remove my name" against the product's warm register

## 9. Web: remove my name and filter (PR 9)
Depends on: 4, 7.

- [x] 9.1 [sonnet] On `StoryReadPage`, show a quiet "Remove my name" action to the named member who is not the author. It confirms in a small dialog, calls the delete, and refreshes the story. Handle the `story_teller_named` and `story_teller_removed` notification types in the notifications list (link to the story). Verify with component tests
- [x] 9.2 [sonnet] Add a "Told by" filter to the legacy's `StoriesSection`, listing the tellers present in the loaded stories and filtering as design D10 describes. Verify with component tests for member, person and clearing the filter, then run `just validate-frontend`
- [x] 9.3 [sonnet] Add a Playwright scenario: name the subject on the edit page, see the byline on the read page and the card, and filter by teller. Verify with `npm run test:e2e`

## 10. Docs
Depends on: 5.

- [x] 10.1 [haiku] Add a "People and tellers" section to `apps/docs/docs/developer-guide/world-api.md` covering `teller_person_id`, the `people` collection, `listPeople` and the `person` change kind. Verify that `just docs-build` succeeds

## 11. Verification and archive
Depends on: 1–10.

- [ ] 11.1 [main] In the compose stack, as an `advocate`, write a story and name the legacy's subject as teller, confirming if the subject has no account. Record the byline on the read page, the legacy story card and Overview's recent stories. Change the teller to "Someone else…" without confirming and record that it cannot save. Then confirm and record that it saves
- [ ] 11.2 [main] As the author, name a second member on a `private` draft and record that no notification exists. Publish and record exactly one notification for that member. As that member, choose "Remove my name", then record the byline as author-only, the author's notification, and that naming them again is refused
- [ ] 11.3 [main] As a third user who is not a member, call `/api/persons/match-candidates?name=` with the new teller's name and with a photo-tagged person's name, and record that neither is returned and that a private subject appears only after the manager opts in. Remove the opt-in and repeat, checking the count and a direct identifier. Record the snapshot `people` collection and a sync after a teller change, for a member who can read the story and for one who cannot (304 and no changed items)
- [ ] 11.4 [main] Delete the story naming the new person and record that the person record is gone. Request an export and record the teller and `people` sections
- [ ] 11.5 [main] On staging, repeat 11.1 and 11.2 and record the `core_api_story_teller_changes_total` counts
- [ ] 11.6 [main] Archive the change with `/opsx:archive` after the last PR merges. If `story-attachments` archived first, rebase this change's `world-snapshot` deltas on its text before archiving
