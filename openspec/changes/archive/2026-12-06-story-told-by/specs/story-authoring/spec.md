## MODIFIED Requirements

### Requirement: Plain edit surface
The system SHALL provide a plain editing page at `/legacy/:legacyId/story/:storyId/edit` (existing stories) and `/legacy/:legacyId/story/new` (new stories) containing only: a title field, the story body editor, a visibility control, a "Told by" control, an autosave indicator, and one unobtrusive entry point to the AI workspace. It SHALL NOT show resizable panels, a tool rail, AI panels, or session controls. The "Told by" control SHALL read "Told by you" until the author names someone. It SHALL offer the legacy's subject, its members and the people without accounts the author may name, plus "Someone else…" to name a new person with the required confirmation. It SHALL save with the story's other fields.

#### Scenario: Author opens the edit page
- **WHEN** an author navigates to a story's edit page
- **THEN** they see title, body, visibility, "Told by", and a save indicator — and nothing from the Evolve workspace

#### Scenario: Mobile editing
- **WHEN** the edit page is viewed at 390px width
- **THEN** it renders as a single column with no horizontal scroll

#### Scenario: Author names the subject as teller
- **WHEN** the author chooses the legacy's subject in "Told by"
- **THEN** the control shows the subject's name and the teller is saved with the next autosave

#### Scenario: Author names someone new
- **WHEN** the author chooses "Someone else…", types "Rose Walsh" and confirms she knows her words are kept here
- **THEN** the teller is saved as Rose Walsh, and without the confirmation it cannot be saved
