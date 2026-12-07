# story-authoring

## Purpose

The plain Edit surface for a story: create/edit routes, create-on-first-input semantics, debounced autosave, visibility control, working-title derivation, and render-time placeholder display for empty drafts. This is the writing surface of the story lifecycle — see `story-reading` for the read-only surface and `evolve-workspace` for the AI workspace.

## Requirements

### Requirement: Plain edit surface
The system SHALL provide a plain editing page at `/legacy/:legacyId/story/:storyId/edit` (existing stories) and `/legacy/:legacyId/story/new` (new stories) containing only: a title field, the story body editor, a visibility control, a "Told by" control, the story's attached photos with an "Add photos" control, an autosave indicator, and one unobtrusive entry point to the AI workspace. It SHALL NOT show resizable panels, a tool rail, AI panels, or session controls. The "Told by" control SHALL read "Told by you" until the author names someone. It SHALL offer the legacy's subject, its members and the people without accounts the author may name, plus "Someone else…" to name a new person with the required confirmation. It SHALL save with the story's other fields.

#### Scenario: Author opens the edit page
- **WHEN** an author navigates to a story's edit page
- **THEN** they see title, body, visibility, "Told by", attached photos with "Add photos", and a save indicator — and nothing from the Evolve workspace

#### Scenario: Mobile editing
- **WHEN** the edit page is viewed at 390px width
- **THEN** it renders as a single column with no horizontal scroll

#### Scenario: Adding and removing photos
- **WHEN** the author adds two photos with "Add photos" and then removes one
- **THEN** the remaining photo shows among the story's attached photos, the removed one does not, and neither was added to a legacy's gallery

#### Scenario: A photo fails to upload
- **WHEN** a photo's upload fails
- **THEN** the edit page says so quietly beside that photo, offers a retry, and the story's text and other photos are unaffected

#### Scenario: Author names the subject as teller
- **WHEN** the author chooses the legacy's subject in "Told by"
- **THEN** the control shows the subject's name and the teller is saved with the next autosave

#### Scenario: Author names someone new
- **WHEN** the author chooses "Someone else…", types "Rose Walsh" and confirms she knows her words are kept here
- **THEN** the teller is saved as Rose Walsh, and without the confirmation it cannot be saved

### Requirement: Create affordances lead to the edit page without writes
Every story-create affordance (legacy profile "Add Story", dashboard quick action, story-hub legacy picker, question cards on Overview and on the legacy page, draft CTAs) SHALL navigate to the edit page in at most one click and SHALL NOT cause any API write on navigation. Question cards SHALL open the edit page seeded with their question as a quote in the body.

#### Scenario: Clicking Write a Story
- **WHEN** a user activates any create affordance
- **THEN** the plain edit page opens and no story, session, or conversation record has been created

#### Scenario: Quick capture from a question card
- **WHEN** a user chooses "Write about it" on a question card (e.g. "What was on Karen's kitchen table every morning?")
- **THEN** the edit page opens with the question seeded as a quote in the body, and no API write has occurred

#### Scenario: Writing from the legacy page
- **WHEN** a user chooses "Write about it" on the question card in a legacy page's sidebar
- **THEN** the plain edit page opens seeded with the question, and no story, conversation or evolution session has been created

### Requirement: Story record is created on first input
For a new story, the system SHALL create the story record (as a draft) automatically on the user's first content input — never on navigation, and without requiring a manual "Save draft" action. Adding a photo SHALL count as content input. After creation, the URL SHALL reflect the real story id such that browser back returns to the page the user came from, not to the `new` route. If the user leaves without any input, nothing SHALL be persisted.

#### Scenario: User types a first character
- **WHEN** a user on the new-story page enters their first input
- **THEN** a draft story record is created and subsequent edits save to it

#### Scenario: User adds a photo before typing
- **WHEN** a user on the new-story page adds a photo before typing anything
- **THEN** a draft story record is created and the photo is attached to it

#### Scenario: User abandons an empty new story
- **WHEN** a user opens the new-story page and leaves without typing, adding a photo or saving
- **THEN** no story record exists afterwards

### Requirement: Autosave with calm feedback
The edit page SHALL autosave changes and reflect state through a quiet indicator (e.g. "Saving…" / "Saved"). If a save fails, the user's text SHALL be preserved locally and the page SHALL offer a retry; typed content SHALL never be silently lost. Saves SHALL be serialized — a save triggered while one is already in flight SHALL be queued rather than issued as an overlapping request, so an older in-flight save can never resolve after (and overwrite) a newer one.

#### Scenario: Autosave succeeds
- **WHEN** the user pauses typing
- **THEN** changes are saved and the indicator shows "Saved" without interrupting writing

#### Scenario: Save fails
- **WHEN** a save request fails
- **THEN** the typed content remains in the editor and an unobtrusive retry affordance appears

#### Scenario: Rapid edits during a slow save
- **WHEN** the user keeps typing while a previous autosave is still in flight
- **THEN** no second request is sent until the in-flight one completes, and a save with the latest content follows immediately after

### Requirement: Working title derived from content
When a story is saved without a user-provided title, the system SHALL derive a working title from the first non-empty line of the content — Markdown syntax stripped, truncated to approximately 60 characters on a word boundary — and store it as the story's title. This derived title SHALL appear wherever story titles are shown (dashboard, hubs, lists). The system SHALL NOT persist any placeholder title of the form "Untitled Story – {date}".

#### Scenario: Untitled story with content
- **WHEN** a user saves a story beginning "I remember the lunch we had at the lake that summer…" without a title
- **THEN** the story's title everywhere is "I remember the lunch we had at the lake that summer…" truncated to ~60 characters

#### Scenario: No persisted placeholder titles
- **WHEN** any story is created through any affordance
- **THEN** no stored title matches "Untitled Story – {date}"

### Requirement: Render-time placeholder for empty drafts
A draft with no title and no content SHALL display as "Draft story" plus a relative date, generated at render time. This placeholder SHALL never be persisted or sent to the API.

#### Scenario: Empty draft in a list
- **WHEN** an empty draft appears in the dashboard or a hub
- **THEN** it displays "Draft story" with a relative date, and its stored title remains empty

### Requirement: Sharing a new capture requires a deliberate choice of legacy
A newly captured story and source SHALL begin author-only. Sharing SHALL offer named legacy audiences and SHALL display applicable linked legacies, complete files and derived text before confirmation. A gallery photo SHALL identify its existing gallery audience even on a personal story. Server writes SHALL refuse public publication of a captured story and public placement of a capture source.

#### Scenario: A family shares with a linked legacy
- **WHEN** the author chooses to share a capture with Karen's legacy and a link also grants access to Pat's legacy
- **THEN** the preview names both legacies and the material their members may open before the author confirms

#### Scenario: Public publishing requested directly
- **WHEN** a client requests public visibility for a captured story, or attaches a capture source to an already public story
- **THEN** the service rejects the write and preserves the prior audience

#### Scenario: A capture source as legacy artwork
- **WHEN** a legacy's creator sets a capture source as the legacy's profile or background image
- **THEN** the service rejects the write and the legacy's artwork is unchanged

#### Scenario: An ordinary story goes public
- **WHEN** the author of a story with no capture source makes it public
- **THEN** the story becomes public as before
