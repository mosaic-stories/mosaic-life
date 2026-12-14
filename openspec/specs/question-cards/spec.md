# question-cards Specification

## Purpose

The question cards the web app shows on Overview and on a legacy page: which question is shown, how a member writes about it, talks it through, asks for another or puts it away, and how the cards stay calm and current.
## Requirements
### Requirement: Overview shows one question
Overview SHALL show a question card in the place the story prompt card held, with one open question from one legacy, naming that legacy. The legacy SHALL be the one where the member most recently wrote, among legacies where the member is `advocate` or above. The card SHALL NOT be shown when the member contributes to no legacy or no question is open. The card SHALL obtain questions only through the World API client.

#### Scenario: Member with two legacies
- **WHEN** a member who wrote in "Karen Hewitt" yesterday and in "Bernard Okafor" last month opens Overview
- **THEN** the card shows a question for Karen Hewitt's legacy

#### Scenario: Admirer everywhere
- **WHEN** a member who is `admirer` in every legacy opens Overview
- **THEN** no question card is shown and no questions request is made

#### Scenario: Story prompt retired
- **WHEN** a member opens Overview
- **THEN** no story prompt card is shown and no request is made to the story prompt API

### Requirement: The legacy page shows questions for that legacy
The legacy page sidebar SHALL show a question card for that legacy, in the place the story prompt widget held, to members who can contribute. It SHALL show one question at a time.

#### Scenario: Contributor opens a legacy
- **WHEN** an `advocate` opens a legacy that has open questions
- **THEN** the sidebar shows one of that legacy's questions

#### Scenario: Admirer opens a legacy
- **WHEN** an `admirer` opens a legacy
- **THEN** the sidebar shows no question card

### Requirement: Writing about a question
Each question card SHALL offer "Write about it". It SHALL open the plain edit page for the card's legacy with the question seeded as a quote, writing nothing on navigation. When the edit page creates the draft on the member's first input, the question SHALL be recorded as answered with that story. If the member leaves without typing, nothing SHALL be recorded.

#### Scenario: Member writes
- **WHEN** a member chooses "Write about it", types a first sentence and returns to Overview
- **THEN** the draft exists and that question is no longer offered to the member

#### Scenario: Member changes their mind
- **WHEN** a member chooses "Write about it" and leaves the edit page without typing
- **THEN** no story exists and the question is still offered

### Requirement: Talking a question through
Each question card SHALL offer "Talk it through". It SHALL start a biographer conversation from the question and open the legacy's AI chat on that conversation, where the biographer's opening streams in as it does for other seeded conversations.

#### Scenario: Member talks it through
- **WHEN** a member chooses "Talk it through" on a question
- **THEN** the legacy's AI chat opens on a biographer conversation whose first message is the question, and the biographer's reply begins

### Requirement: Another question and not now
Each question card SHALL offer a way to see another question, which SHALL NOT write anything, and "Not now", which SHALL put the shown question away for the member and show the next one. A question put away SHALL stay hidden on every device. When no further question is open, the card SHALL disappear.

#### Scenario: Another question
- **WHEN** a member asks for another question
- **THEN** a different open question is shown and no response is recorded

#### Scenario: Not now on another device
- **WHEN** a member chooses "Not now" on a question on their laptop and later opens the same legacy on their phone
- **THEN** that question is not shown on the phone

#### Scenario: Last question put away
- **WHEN** a member chooses "Not now" on the only open question
- **THEN** the card is no longer shown

### Requirement: Why a question is asked
A gap question card SHALL let the member see why it is being asked, using the reason the engine returns. Starter questions SHALL show no reason.

#### Scenario: Asking why
- **WHEN** a member looks at why the question "Where did Karen call home?" is being asked
- **THEN** the card shows "No home has been described yet"

### Requirement: Calm question cards
Question cards SHALL NOT show counts of questions, progress, streaks, badges, scores, deadlines or urgency, and SHALL NOT reorder or animate to draw attention. Copy SHALL use the warm register of the rest of the product.

#### Scenario: Several questions open
- **WHEN** a legacy has many open questions for a member
- **THEN** the card shows one question and nothing on the page states how many remain

### Requirement: Question cards stay current
A question card SHALL reflect the member's own responses at once. Both cards SHALL refresh when the member returns to the tab. On the legacy page, the card SHALL also refresh when an event stream the page already holds for that legacy reports a change. Showing a question card SHALL NOT open an event stream of its own.

#### Scenario: Gap filled while the tab was in the background
- **WHEN** a member has a legacy page open in a background tab showing "Where did Karen call home?", another member's story describing Karen's home becomes visible to them, and the member returns to the tab
- **THEN** the card stops showing that question without a page reload

#### Scenario: No extra stream
- **WHEN** a member opens a legacy's Stories section with a question card in the sidebar
- **THEN** the number of open event streams for that member is the same as without the card

### Requirement: Saying it out loud
Each question card SHALL offer "Say it out loud" beside "Write about it" and "Talk it through". It SHALL open the recorder for the card's legacy with the question shown above it, writing nothing until the member keeps a recording. The recording capture SHALL name the question, so the answer is recorded when the draft is made. If the member leaves without keeping a recording, nothing SHALL be recorded and the question SHALL still be offered.

#### Scenario: Member says it out loud
- **WHEN** a member chooses "Say it out loud" on "What was on Karen's kitchen table every morning?", records a minute and keeps it
- **THEN** the recording uploads, a draft beginning with the question is made from it, and the question is no longer offered to the member

#### Scenario: Member changes their mind
- **WHEN** a member chooses "Say it out loud" and leaves the recorder without keeping a recording
- **THEN** nothing is uploaded or recorded, and the question is still offered
