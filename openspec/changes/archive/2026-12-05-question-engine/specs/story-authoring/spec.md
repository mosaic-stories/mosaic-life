## MODIFIED Requirements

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
