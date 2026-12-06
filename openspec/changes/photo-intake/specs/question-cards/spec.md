## MODIFIED Requirements

### Requirement: Writing about a question
Each question card SHALL offer a way to write: "Write about it" on most questions, and "Tell the story of this photo" on a photo question. It SHALL open the plain edit page for the card's legacy with the question seeded as a quote and, for a photo question, with the photo shown, writing nothing on navigation. When the edit page creates the draft on the member's first input, the question SHALL be recorded as answered with that story, and a photo question's photo SHALL be attached to it. If the member leaves without typing, nothing SHALL be recorded.

#### Scenario: Member writes
- **WHEN** a member chooses "Write about it", types a first sentence and returns to Overview
- **THEN** the draft exists and that question is no longer offered to the member

#### Scenario: Member changes their mind
- **WHEN** a member chooses "Write about it" and leaves the edit page without typing
- **THEN** no story exists and the question is still offered

#### Scenario: Telling the story of a photo
- **WHEN** a member chooses "Tell the story of this photo" and types a first sentence
- **THEN** the draft exists with the photo attached to it as an illustration, and that photo question is no longer offered to the member

### Requirement: Talking a question through
A question card whose question can be answered by conversation SHALL offer "Talk it through". It SHALL start a biographer conversation from the question and open the legacy's AI chat on that conversation, where the biographer's opening streams in as it does for other seeded conversations. A card whose question can be answered only by a story SHALL NOT offer it.

#### Scenario: Member talks it through
- **WHEN** a member chooses "Talk it through" on a question
- **THEN** the legacy's AI chat opens on a biographer conversation whose first message is the question, and the biographer's reply begins

#### Scenario: Photo question
- **WHEN** a member is shown a photo question
- **THEN** the card offers no "Talk it through"

## ADDED Requirements

### Requirement: Photo question cards show the photo
A photo question card SHALL show the photo it asks about, with its caption, date and location when the photo has them, and with its description as alternative text when it has one. The card SHALL obtain the photo only through the World API client and the media read rule. It SHALL NOT show how many photos have no story.

#### Scenario: Photo question on Overview
- **WHEN** a member's Overview card shows a photo question for a photo dated "Summer 1987"
- **THEN** the card shows the photo, "Summer 1987" and the question, and no count of other photos

#### Scenario: Photo removed meanwhile
- **WHEN** the photo a card shows is deleted before the member acts
- **THEN** the card moves to the next question without an error
