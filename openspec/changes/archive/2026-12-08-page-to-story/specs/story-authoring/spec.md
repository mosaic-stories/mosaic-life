## MODIFIED Requirements

### Requirement: Plain edit surface
The system SHALL provide a plain editing page at `/legacy/:legacyId/story/:storyId/edit` (existing stories) and `/legacy/:legacyId/story/new` (new stories) containing only: a title field, the story body editor, a visibility control, an autosave indicator, one unobtrusive entry point to the AI workspace, and, when the story has source attachments, a sources panel showing them. It SHALL NOT show a tool rail, AI panels, or session controls. The sources panel SHALL sit beside the editor on wide screens, resizable, and above the editor folded on narrow screens, and SHALL show each source page with a way to read its derived text.

#### Scenario: Author opens the edit page
- **WHEN** an author navigates to a story's edit page
- **THEN** they see title, body, visibility, and a save indicator — and nothing from the Evolve workspace

#### Scenario: Mobile editing
- **WHEN** the edit page is viewed at 390px width
- **THEN** it renders as a single column with no horizontal scroll

#### Scenario: Story captured from a letter
- **WHEN** an author opens the edit page of a story whose sources are two photographed pages, on a wide screen
- **THEN** the pages are shown beside the text in order, and the author can read each page's transcription

#### Scenario: Captured story on a phone
- **WHEN** the same story is opened at 390px width
- **THEN** the pages are folded above the editor behind a "Show the pages" control, and there is no horizontal scroll

#### Scenario: Story with no sources
- **WHEN** an author opens the edit page of a story with no source attachments
- **THEN** no sources panel is shown

## ADDED Requirements

### Requirement: Drafts made from a capture are created by the server
A draft made from a capture SHALL be created by the server when the capture is read, or when its member chooses to write it themselves, and not by input on the edit page. This is the one exception to creating a story on first input. Such a draft SHALL open on the normal edit page and save like any other draft.

#### Scenario: Opening a captured draft
- **WHEN** a member follows their capture to its draft
- **THEN** the edit page opens on the existing draft, and no second story is created by typing

#### Scenario: Abandoning a captured draft
- **WHEN** a member opens a captured draft and leaves without typing
- **THEN** the draft remains in their drafts with its pages
