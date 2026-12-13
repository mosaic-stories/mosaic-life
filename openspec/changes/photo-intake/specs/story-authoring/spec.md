## MODIFIED Requirements

### Requirement: Create affordances lead to the edit page without writes
Every story-create affordance (legacy profile "Add Story", dashboard quick action, story-hub legacy picker, question cards on Overview and on the legacy page, draft CTAs) SHALL navigate to the edit page in at most one click and SHALL NOT cause any API write on navigation. Question cards SHALL open the edit page seeded with their question as a quote in the body. A photo question card SHALL also open it with its photo shown among the story's photos, marked as not yet attached.

#### Scenario: Clicking Write a Story
- **WHEN** a user activates any create affordance
- **THEN** the plain edit page opens and no story, session, or conversation record has been created

#### Scenario: Quick capture from a question card
- **WHEN** a user chooses "Write about it" on a question card (e.g. "What was on Karen's kitchen table every morning?")
- **THEN** the edit page opens with the question seeded as a quote in the body, and no API write has occurred

#### Scenario: Writing from the legacy page
- **WHEN** a user chooses "Write about it" on the question card in a legacy page's sidebar
- **THEN** the plain edit page opens seeded with the question, and no story, conversation or evolution session has been created

#### Scenario: Telling the story of a photo
- **WHEN** a user chooses "Tell the story of this photo" on a photo question card
- **THEN** the edit page opens with the photo shown and the question seeded, and no story, attachment or response has been created

## ADDED Requirements

### Requirement: Photos shown before the first input are attached with the draft
When the edit page opens a new story with photos already shown, the photos SHALL be attached to the draft as illustrations when the draft is created on the member's first input. If attaching fails, the draft and its text SHALL be kept and the page SHALL offer to retry attaching. If the member leaves without typing, nothing SHALL be attached or created. The member SHALL be able to remove a shown photo before or after the draft exists.

#### Scenario: First input with a photo shown
- **WHEN** a member opens the edit page from a photo question and types a first sentence
- **THEN** the draft exists and the photo is attached to it as an illustration

#### Scenario: Attaching fails
- **WHEN** the draft is created but attaching the photo fails
- **THEN** the typed text is saved in the draft and the page offers to retry attaching the photo

#### Scenario: Photo removed before typing
- **WHEN** a member removes the shown photo and then types
- **THEN** the draft is created with no photo attached
