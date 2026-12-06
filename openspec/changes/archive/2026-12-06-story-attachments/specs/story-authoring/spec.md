## MODIFIED Requirements

### Requirement: Plain edit surface
The system SHALL provide a plain editing page at `/legacy/:legacyId/story/:storyId/edit` (existing stories) and `/legacy/:legacyId/story/new` (new stories) containing only: a title field, the story body editor, a visibility control, the story's attached photos with an "Add photos" control, an autosave indicator, and one unobtrusive entry point to the AI workspace. It SHALL NOT show resizable panels, a tool rail, AI panels, or session controls.

#### Scenario: Author opens the edit page
- **WHEN** an author navigates to a story's edit page
- **THEN** they see title, body, visibility, attached photos with "Add photos", and a save indicator — and nothing from the Evolve workspace

#### Scenario: Mobile editing
- **WHEN** the edit page is viewed at 390px width
- **THEN** it renders as a single column with no horizontal scroll

#### Scenario: Adding and removing photos
- **WHEN** the author adds two photos with "Add photos" and then removes one
- **THEN** the remaining photo shows among the story's attached photos, the removed one does not, and neither was added to a legacy's gallery

#### Scenario: A photo fails to upload
- **WHEN** a photo's upload fails
- **THEN** the edit page says so quietly beside that photo, offers a retry, and the story's text and other photos are unaffected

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

## ADDED Requirements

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
