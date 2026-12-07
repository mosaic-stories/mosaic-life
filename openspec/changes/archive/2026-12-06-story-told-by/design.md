## Context

Facts from the code at `ecfd640`:

- **Stories.** `stories.author_id` is the only person on a story (`models/story.py:31`). `StorySummary` and `StoryDetail` carry `author_name`, `author_username` and `author_avatar_url` (`schemas/story.py:97, 178`). Create and update go through `StoryCreate` and `StoryUpdate` on `/api/stories`. Status cannot change on update.
- **Persons.** `persons` holds `canonical_name`, aliases, dates and locations, with no owner and no link to users (`models/person.py`). Person records are created in two places: legacy creation (`services/legacy.py:281`, which also accepts any existing `person_id`), and photo tagging by name (`services/media.py:1166`). `kg_nodes.person_id` is set only on the subject node (`services/knowledge.py:221`). `legacy_links.person_id` relies on two legacies sharing a subject.
- **The directory that exists today.** `GET /api/persons/match-candidates` (`routes/person.py:19`, `services/person.py:56`) needs only a session. It ranks every person in the instance by trigram similarity and returns name, year ranges and `legacy_count`. Its only client is `LegacyCreation.tsx` (via `usePersonMatch`), which uses it to suggest that the new legacy's subject may already have one. People tagged in photos are already returned. `GET /api/persons/search` is scoped to one legacy's subject and photo tags, and needs membership.
- **Display names.** Renaming a legacy does not touch its person's `canonical_name` (`services/legacy.py:949`), so the two can drift.
- **Notifications.** `services/notification.py:create_notification(db, user_id, notification_type, title, message, link, actor_id, resource_type, resource_id)`. Types are free strings such as `story_reaction`.
- **World.** `WorldStory` has `id, title, author_id, visibility, status, created_at` (`schemas/world.py:99`). `WorldUser` has `id, name`. `world_changes.ref_type` is limited by a check constraint to `node, claim, story, user, legacy, member, state` (`models/world.py:57-74`). The tripwire tracks `Story` changes only to `title`, `visibility` and `status`, plus deletes (`tests/world_tripwire.py:135`).
- **Web.** The author is shown by `UserLink` or plain text in five places (listed in the proposal). The legacy's story list loads in full, with no pagination, so a client-side filter is enough there.
- **Extraction** does not read `author_id` (`services/entity_extraction.py:21`), so it is unaffected.

## Goals / Non-Goals

**Goals:**

- A teller on a story, set by the author, shown wherever the author is shown, and carried in the World snapshot.
- Principle 17 as tested rules: no directory, visibility only through use, a stored confirmation, and removal when nothing uses a record.
- One service that C, D and E call to preset a teller.

**Non-Goals:** as listed in the proposal.

## Decisions

### D1: What a teller is (Open Question 1)

- **(a) A `persons` record.** `stories.teller_person_id` is a nullable FK to `persons`, `ON DELETE SET NULL`. Subjects already are persons, and members and people without accounts become persons. This is one identity that circles can group later, and it already backs knowledge entities.
- **(b) A knowledge entity.** Entities are per legacy and gathered by a machine, so a story in two legacies would need two tellers. Entities can also be disputed out of view.
- **(c) A typed name on the story.** Cheapest. But it cannot be filtered across stories, cannot follow a member's rename, and cannot be grouped by circles.

**Recommendation: (a).**

### D2: Members and person records (Open Question 2)

- **(a) Backfill a person for every user.** This creates a record for every account, most never used, and each one is a new row to protect.
- **(b) On first need.** `persons.user_id` is a nullable FK to `users`, with a unique partial index. The teller service gets or creates the member's record the first time they are named. The record's `canonical_name` is set from `users.name`, but display always reads the user's current name.
- **(c) Never link.** A teller would be either a user or a person, which doubles every query and every circle rule later.

**Recommendation: (b).** `persons.created_by_user_id` is a nullable FK to `users`, `ON DELETE SET NULL`. It is filled for records made by this change and by photo tagging from now on. Existing records keep null.

### D3: Naming a member (Open Question 3)

- **(a) No notice.** A member could be quoted without knowing it.
- **(b) Notify, with removal.**
  - A `story_teller_named` notification is sent once, when the story first becomes readable to the named member, including through a later membership or link grant without another story save. That can be at creation, publish, a visibility change or a teller change. Repeats are prevented by checking for an existing notification with the same `resource_id`, user and type.
  - `DELETE /api/stories/{story_id}/teller` is allowed only for the named member, who must be able to read the story. It clears the teller, inserts a row into `story_teller_declines (story_id, user_id, created_at)` (PK on both ids, both FKs `ON DELETE CASCADE`), and notifies the author (`story_teller_removed`).
  - Naming a member who has declined on that story answers 422.
- **(c) Consent first.** It needs a pending state on every story, and it blocks the author on someone else's timing.

**Recommendation: (b).**

### D4: Confirmation for people without accounts (Open Question 4)

- **(a) Required confirmation.** `stories.teller_confirmation` is `knows` or `deceased` (check constraint), with `teller_confirmed_by` and `teller_confirmed_at`.
  - It is required whenever the named teller has no account, including a legacy subject.
  - It is cleared whenever the teller changes, and asked for again.
  - Copy: "Rose knows her words are being kept here" / "Rose has died". The copy is reviewed by the owner.
- **(b) A line of copy.** It satisfies the letter of principle 17 but cannot be tested.
- **(c) Nothing.** Then consent exists only for recordings.

**Recommendation: (a).** `recording-to-story` can satisfy this with the recorder's consent: when a capture records a person, D's confirmation is written to these fields too, so the member is asked once.

**Privacy requests.** Link to the existing public /privacy contact (support@mosaiclife.me) from the teller help. Name the available remedies: correct or remove a byline, redact words, or withdraw a source. Support verifies the request privately before acknowledging any private material, reviews affected contributors and replies privately with the outcome. Submission itself grants no access and changes no content.

### D5: Closing the directory (Open Question 5)

- **(a) Subject-only matching.**
  - `find_match_candidates` joins `legacies` and keeps only persons that are some legacy's `person_id`.
  - `create_legacy` refuses (404, the same as an unknown id) a `person_id` that is not a legacy subject.
  - Photo-tagged people are protected by the same rule. They are exposed today.
- **(b) Match within the caller's legacies only.** This breaks the purpose of matching, which is finding another family's legacy for the same person in order to link them.
- **(c) A flag on teller records.** It is easy to forget on the next path that creates people, and it leaves photo tags exposed.

**Owner selection, 2026-12-05.** Scope subject matching to discoverable legacies. A signed-in viewer may match a subject through a public legacy, a private legacy they may already discover, or a private legacy whose manager explicitly enabled subject discovery. Store the opt-in per legacy, off for existing and new private legacies. A manager can turn it off again in legacy settings. Explain that it shares the subject's name and years for matching and grants no access to stories or files.

Filter qualifying associations before ranking, pagination and `legacy_count`. Use the same predicate for a supplied `person_id` at creation and for related legacy suggestions so hidden associations stay hidden even for a person shared by two legacies. A hidden identifier gives the same response as an unknown one.

**Visible people for a caller in a legacy** is one function, `visible_people(db, caller, legacy_id)`. It is the subject, plus non-pending members (as users, with their person if one exists), plus persons without accounts that are:

- the teller of a story the caller can read in the legacy (`readable_story_filters`);
- tagged in that legacy's photos the caller can see (the media read rule from `story-attachments` once it ships; until then, membership as `search_persons` does today);
- created by the caller.

The teller choice validation, `listPeople` and `search_persons` all use it.

### D6: Editing and removing person records (Open Questions 6, 7)

- **Orphan rule.** `remove_unused_person(db, person_id)` runs in the same transaction as any removal of a use. It deletes the record when it has no `user_id`, is not a legacy's `person_id`, is not on a `kg_nodes.person_id`, is not in `media_persons`, and is not any story's teller. It is called from story delete, teller change, photo untag and media delete.
- **Account deletion, (a).** The member's linked person is deleted, which sets the teller to null on every story through the FK. If it is a legacy's `person_id`, `user_id` is set to null instead. The affected stories' legacies are noted (`story.updated`) before the commit.
  - (b) would keep their name on others' stories after they chose to leave.
  - (c) would keep an empty placeholder.
- **Renaming, (a).** `PATCH /api/persons/{person_id}` with `{name}` is allowed only for `created_by_user_id`. It is refused (409) when another user's story names the record or a photo owned by someone else tags it. It is never allowed for subjects or linked records. Renaming notes `person.updated` in each legacy where a story names the person.
  - (b) lets one family member rename someone in another's stories.
  - (c) leaves typos permanent.

### D7: Where teller writes live, and the preset for C, D, E

- **(a) A `teller` field on story create and update, plus one World read.** Recommended.
  - `StoryCreate` and `StoryUpdate` accept `teller`, which is one of:
    - `null` (clear; author told it)
    - `{"kind": "subject", "legacy_id"}`
    - `{"kind": "member", "user_id"}`
    - `{"kind": "person", "person_id"}`
    - `{"kind": "new", "name", "confirmation"}`
  - Both `kind: subject` and `kind: person` take `confirmation` when the named person has no account. Omitting the field leaves the teller unchanged.
  - Responses carry `teller: {person_id, kind, name, user_id?, confirmation?}` or `null`. `confirmation` is returned only to the author.
  - `services/teller.py` exposes `resolve_teller(db, story, author_id, choice) -> Person | None`. It validates against D5's visible people and the declines, applies D4, gets or creates the person, and notes the change.
  - C, D and E pass the same `choice` from their capture request into the draft they create.
- **(b) Separate World writes for tellers** (`PUT …/stories/{id}/teller`). Story writes are not in the World API yet, so this would split one story's fields across two surfaces.

**Recommendation: (a).** The World API gains only `listPeople`, `GET /api/world/v1/legacies/{legacy_id}/people`, which returns `{people: [{kind, person_id?, user_id?, name}]}` to `advocate` and above and an empty list to others. Removing one's name stays on `/api/stories`, beside the other story writes.

### D8: Display names

The name is resolved in one place in `services/teller.py` and reused by story schemas, the snapshot and export:

- If the teller is the subject of one of the story's legacies that the viewer may know (a public legacy, or one they are a non-pending member of; public only for an anonymous viewer), the name is that legacy's name, taken from the primary legacy first among those. A private legacy the viewer is not in never names the teller, so its name cannot reach them through a story it shares with a public legacy.
- Otherwise, for a linked member, it is `users.name`.
- Otherwise it is `canonical_name`.

The byline drops the teller when the teller is the author's own person.

### D9: Snapshot

- `WorldStory` gains `teller_person_id: UUID | null`.
- `WorldView` gains `people: [WorldPerson{id, name, kind, user_id?}]`, made of the tellers of the returned stories, sorted by name then id. `WorldPresent` gains `people`.
- The subject's entry uses kind `subject`. It is in addition to the subject's knowledge node, which is unchanged.
- The migration adds `person` to `ck_world_changes_ref_type`. `_COLLECTION_OF_REF` maps it to `people`.
- Teller changes go through `note_story_fanout(..., "story.updated")`. A rename notes `person.updated`. A user rename already notes its change through the `users` path.
- The tripwire adds `teller_person_id` to the tracked `Story` columns. A test covers rename.

### D10: Filtering by teller

The legacy's story list filters on the client, from the loaded summaries, which carry `teller`. Filtering by member M matches `teller.user_id == M` or `teller is null and author_id == M`. World clients filter the snapshot the same way. No server filter parameter is added. One can follow if a list is ever paginated.

### Data model

| Table | Change |
|---|---|
| `legacies` | Per-legacy subject discovery opt-in, default false for existing and new rows |
| `persons` | `+ created_by_user_id` UUID null, FK `users` SET NULL. `+ user_id` UUID null, FK `users` SET NULL, unique where not null |
| `stories` | `+ teller_person_id` UUID null, FK `persons` SET NULL, indexed. `+ teller_confirmation` varchar(16) null, check `knows`/`deceased`. `+ teller_confirmed_by` UUID null, FK `users` SET NULL. `+ teller_confirmed_at` timestamptz null |
| `story_teller_declines` | new: `story_id`, `user_id` (PK; both CASCADE), `created_at` |
| `world_changes` | check constraint gains `person` |

### Observability

- **Spans:** `story.teller.set` (attributes `story_id`, `teller_kind`), `story.teller.remove`, `world.people.read` (`legacy_id`, `count`), `person.rename`.
- **Metrics:** `core_api_story_teller_changes_total{kind="subject|member|person|new|cleared", actor="author|teller"}`, and `core_api_persons_removed_total{reason="unused|account_deleted"}`.
- **Logs:**
  - `story.teller_set` (`story_id`, `user_id`, `teller_kind`, `confirmation`)
  - `story.teller_removed` (`story_id`, `user_id`)
  - `person.removed` (`person_id`, `reason`)
  - `person.match_candidates` keeps its fields but drops `search_name`.
  - Person names are never logged.

## Risks / Trade-offs

- [Two changes modify the same `world-snapshot` requirements. `story-attachments` adds media to the snapshot] → Whichever change archives second rebases its MODIFIED text on the first. Both migrations rewrite `ck_world_changes_ref_type`, so the one that merges second must list `media` and `person` together.
- [A shared person reveals another legacy] → Filter associations before counting and before listing related legacies.
- [The orphan rule misses a use added by a later change] → `remove_unused_person` lists its uses in one place, with a test per use. Later changes that reference `persons` add to it.
- [A member named on a personal story or draft never learns of it] → Nobody else can see that naming either. The notice comes when the story becomes readable to them.
- [The subject's display name differs between legacies when a story belongs to two legacies about the same person] → D8 prefers the primary legacy, which is the one the author wrote in.
- [Extraction gathers "my brother" relative to the subject, while the teller means their own brother] → This is unchanged and a non-goal. It is noted for `knowledge-curation`.
- [Matching is narrowed while someone is creating a legacy] → Private subjects outside the viewer’s grants disappear unless their family opts in. That is the intended effect.

## Migration Plan

1. One additive migration for the data model table above. `upgrade`, `downgrade -1` and `upgrade` must round-trip. Existing rows are unchanged. The downgrade drops the new columns and table, and restores the ref-type constraint after deleting any `person` change rows.
2. The matching and legacy-creation fixes ship first and alone. They are a privacy fix and are safe without the rest.
3. Service, schemas and routes, then the snapshot and `listPeople` with the regenerated contract. Nothing in the web app sets a teller yet.
4. Web: the byline (which shows only the author until a teller exists), then the edit control, then removal and the filter.

**Rollback:** Each web PR reverts on its own. If matching must roll back, disable matching and existing-person reuse until the scoped checks can be restored. Keep opt-in off by default. After that, the downgrade loses tellers, confirmations and declines, and stories fall back to their authors.

## Open Questions

The owner settled proposal questions 1–7 on 2026-12-05, including the revised D5 above. Future considerations:

- Should a person without an account be able to claim their record by signing up later?
- Should the export of a member who is named as teller list the stories that name them, including ones they cannot read? The recommendation is no: they get what they can read.
