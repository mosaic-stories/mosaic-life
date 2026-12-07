## MODIFIED Requirements

### Requirement: Author-only editing
Only the story's author SHALL modify any story-owned state. This covers the story's content, title, visibility, status and teller, and equally its **versions and drafts**, **AI-assisted rewrite output**, and **evolution-session state**. No membership role SHALL grant edit access to another user's story, on any surface, including AI-assisted ones. The one exception SHALL be that a member named as a story's teller may clear their own name from a story they can read, as `story-tellers` describes; that grants no other change.

#### Scenario: Legacy creator cannot edit another's story
- **WHEN** the `creator` of an associated legacy attempts to update a story authored by someone else
- **THEN** the API responds 403 and the story is unchanged

#### Scenario: Reader of a public story cannot rewrite it
- **WHEN** an authenticated user who is not the author requests an AI rewrite of a `public` story
- **THEN** the API responds 403, no new version is created, and the author's existing draft and evolution session are unchanged

#### Scenario: Legacy member cannot manage another author's versions
- **WHEN** a non-pending member of an associated legacy attempts to create, restore, or delete a version of a story authored by someone else
- **THEN** the API responds 403 and no version is created, restored, or deleted

#### Scenario: Named teller clears their name
- **WHEN** a member named as teller of a story they can read, and not its author, clears their name
- **THEN** the story has no teller and every other field of the story is unchanged

#### Scenario: Named teller cannot name someone else
- **WHEN** a member named as teller, and not the author, tries to set the story's teller to another person
- **THEN** the API responds 403 and the teller is unchanged
