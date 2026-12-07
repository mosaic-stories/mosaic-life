## Why

A story today has one name on it: the member who typed it. Many stories are someone else's telling. A grandmother tells it and a grandson types it, or the legacy's subject wrote a letter that a member copies out. The [Capture, Tellers and Circles direction](../../../docs/design/2026-12-capture-and-circles/design.md#told-by) separates the author, who holds the account and the edit rights, from the teller, whose words these are (principle 13). Recordings, pages and photos in the rest of Phase 1 will mostly be other people's tellings, so the teller has to exist before they arrive. This is change B in the [Phase 1 planning frame](../../../docs/design/2026-12-capture-and-circles/phase-1-plan.md).

Naming tellers also brings people who never signed up into the data. Principle 17 says such a record is visible only where a member used it, with no directory. That is not true today. `GET /api/persons/match-candidates` searches every person record in the instance for any signed-in user, including people created by tagging a photo.

## What Changes

- **A story can name its teller.** A story gains an optional teller. When it is empty, the author told it. The teller can be:
  - the subject of one of the story's legacies, for a letter they wrote;
  - a member of one of those legacies;
  - a person without an account, named by the author.
- **Naming grants nothing.** The author keeps every right they have today. The teller gains no read or write access. The author can change or clear the teller at any time.
- **A member who is named is told, and can remove their name.** The notice is sent when the story first becomes readable to them. Removing their name clears the teller, and the author cannot name them on that story again (Open Question 3).
- **Naming a person without an account needs a confirmation.** The author confirms the person knows their words are kept here, or that they have died. The confirmation is stored with the story (Open Question 4).
- **People records.**
  - A member gets a person record the first time they are named as a teller (Open Question 2).
  - A person without an account is visible only through the stories, photos and legacies where a member used them.
  - Matching returns only subjects of legacies the caller may discover. A private legacy enters broader matching only when its family explicitly opts in. This stops any signed-in user from searching tellers and tagged people (Open Question 5).
  - Creating a legacy about an existing person is allowed only for such people.
- **Requests from people without accounts.** The public privacy contact accepts requests about a byline, someone's words or a source. Support verifies the requester privately, reviews other contributors' interests, and communicates the outcome.
- **Where the teller appears.**
  - Bylines read "Told by Rose Walsh · added by Joe Hewitt" wherever a story's author is shown: the reading page, every story card and list, and the edit page.
  - The legacy's story list can be filtered by teller.
- **World API.**
  - Story summaries carry the teller, and the snapshot gains a `people` collection that resolves it.
  - A new read lists the people a member may name as teller in a legacy.
  - The change log gains a `person` reference type.
- **Export and deletion.**
  - The export lists the person records the member created and the teller of each of their stories.
  - A person without an account is removed when the last story, photo tag or legacy that used them is gone.
  - Deleting an account removes that member's own person record and their name from every story they were named on, unless they are a legacy's subject (Open Question 6).

## Capabilities

### New Capabilities

- `story-tellers`: the teller of a story. Who can be named, what naming grants, the confirmation for people without accounts, how a member is notified and removes their name, how the teller is displayed and filtered, and the read of people who may be named.
- `person-records`: people who are not (or not only) accounts. Which person records a caller can see, matching for new legacies, how members are linked to a person, editing a record, export, and when a record is removed.

### Modified Capabilities

- `story-access`: "Author-only editing" gains one exception: the named teller may clear their own name from a story. Everything else stays author-only.
- `story-authoring`: the plain edit surface gains a "Told by" control.
- `story-reading`: the byline shows the teller beside the author.
- `world-snapshot`: story summaries carry the teller, the snapshot resolves the people it names, and naming or changing a teller is a change that sync reports.

`legacy-knowledge`, `world-events` and `legacy-access` are not modified. Knowledge gathering does not use the teller in this change.

## Impact

- **Backend.**
  - Models and migration: `persons` gains `created_by_user_id` and `user_id`; `stories` gains `teller_person_id` and the confirmation fields; a small table for declined namings; `world_changes.ref_type` accepts `person`.
  - New code: `services/teller.py`, and teller fields in `schemas/story.py` and `services/story.py` (create, update, detail, summaries).
  - Changes to existing code:
    - `services/person.py` filters discoverable subject associations before matching and counting;
    - `services/legacy.py` validates `person_id` on create;
    - export and account deletion in `services/settings.py`;
    - the notification type `story_teller_named`.
  - `tests/world_tripwire.py` tracks teller changes.
- **Contract.** `WorldStory` gains `teller_person_id`, the snapshot gains `people`, and a new `listPeople` operation is added. All additive and experimental. Regenerate `contracts/world-v1.openapi.json` and `apps/web/src/sdk/world/schema.d.ts`.
- **Web.**
  - A shared `StoryByline` replaces the author display in `StoryCard`, `StoryCardList`, `RecentStoriesList`, `RecentlyViewedSection` and `StoryViewHeader`.
  - A "Told by" control on `StoryEditPage`.
  - A teller filter in the legacy's stories section.
  - A "Remove my name" action on the reading page for the named member.
- **Phase 1 changes C, D and E.** They preset a teller through the same service and the same `teller` payload (design D7).
- **Cost.** No new infrastructure or model spend.

## Non-goals

- Knowledge gathering that reads a story as told by its teller. Extraction ignores the author today and keeps ignoring the teller. A relationship such as "my brother" is still gathered relative to the story's subject.
- More than one teller per story. A conversation between two people is one story with one teller for now.
- A teller who is a person without an account later claiming the record by signing up. The `user_id` link makes it possible; the claim flow is a later change.
- Circles and grouping tellers (Phase 2), and "Add your telling" (Phase 2, `story-tellings`).
- Matching a member's person record when a new legacy is created about them (the "11:30 club" case). Matching stays subject-only here; `shared-circles` can widen it with a rule of its own.
- A directory or page per person. Entity pages arrive with `knowledge-curation`.
- Recording consent. That is part of `recording-to-story`, which can satisfy this change's confirmation with its own (design D4).

## Open Questions

Owner decisions recorded 2026-12-05. In question order the selections are (a), (b), (b), (a), scoped discovery with family opt-in (revised D5), (a), (a). Confirmation applies to every named person without an account, including a legacy subject. The public privacy contact is available without sign-in.

1. **What is a teller?** (design D1) (a) A `persons` record. (b) A knowledge entity (`kg_nodes`). (c) A typed name stored on the story. Recommendation: **(a)**. It spans legacies, already backs subjects and entities, and is the identity circles will group.
2. **When does a member get a person record?** (design D2) (a) Every user, backfilled now. (b) On first need, when they are first named as a teller. (c) Never: a teller is either a user or a person. Recommendation: **(b)**.
3. **What happens when a member is named?** (design D3) (a) Nothing. (b) They are told and can remove their name, and the author cannot re-name them on that story. (c) The naming waits for their consent. Recommendation: **(b)**.
4. **Does naming a person without an account need a confirmation?** (design D4) (a) Yes: the author confirms the person knows their words are kept here, or has died. It is stored with the story. (b) A line of copy only. (c) Nothing; leave consent to recordings. Recommendation: **(a)**. Principle 17 asks for a tested rule, not copy.
5. **How is the person directory closed?** (design D5) (a) Matching for new legacies returns only people who are the subject of a legacy, and legacy creation accepts only those people. (b) Matching returns only people used in legacies the caller belongs to. That breaks finding another family's legacy to link with. (c) Leave matching global and hide tellers by a flag. Owner selected a revision of (b): an authorized viewer may match the subject, and a private legacy may explicitly opt in to wider matching. Existing private legacies default off.
6. **What happens to a member's person record when they delete their account?** (design D6) (a) It is removed and their name is cleared from every story that named them, unless they are a legacy's subject, in which case it is kept and unlinked. (b) It is kept as a person without an account, frozen at their last name. (c) It is kept with the name "a former member". Recommendation: **(a)**.
7. **Who may correct a person without an account's name?** (design D6) (a) The member who created the record, while nobody else's story or photo uses it. (b) Any author whose story names them. (c) Nobody; create a new record. Recommendation: **(a)**.
