# world-questions Specification

## Purpose

The open questions the World API offers a contributor for a legacy: how gaps in the knowledge layer become questions, who receives them, how members answer or put them away, and the limits that keep reads cheap and private.
## Requirements
### Requirement: A contributor can read a legacy's open questions
The World API SHALL offer a read for one legacy that returns open questions for the caller. Each question SHALL carry a stable identifier, its text, its lens (or none), whether it is a gap question or a starter, the ways it can be answered (`story`, `conversation`, `recording`), and for a gap question the rule, the entity it concerns when there is one, and a written reason. The read SHALL return at most `limit` questions (default 3, maximum 20) and SHALL say whether more exist without stating how many.

#### Scenario: Contributor asks
- **WHEN** an `advocate` reads the questions for a legacy that has no home described
- **THEN** the response includes a gap question with rule `no_home`, no entity, a reason, and answer types `story`, `conversation` and `recording`

#### Scenario: More questions than the limit
- **WHEN** a legacy has six open questions for the caller and the caller asks with the default limit
- **THEN** three questions are returned, `has_more` is true, and no count appears anywhere in the response

### Requirement: Only contributors receive questions
Questions SHALL be returned only to members who may add stories to the legacy (`advocate` and above). Other members SHALL receive an empty list and a viewer showing they cannot contribute. Callers who are not signed in or are not members SHALL be refused without anything being disclosed.

#### Scenario: Admirer asks
- **WHEN** an `admirer` reads the questions for a legacy
- **THEN** the list is empty and the viewer shows the caller cannot contribute

#### Scenario: Non-member asks
- **WHEN** a signed-in user who is not a member reads the questions for a legacy
- **THEN** the request is refused as for any World read, and no question is returned

### Requirement: Questions follow what the caller can see
Questions SHALL be derived only from the caller's own view of the legacy, as the snapshot defines it. A question SHALL NOT name an entity the caller cannot see, and SHALL NOT exist only because of knowledge the caller cannot see. Suggested and confirmed entities SHALL be eligible; entities whose identity is disputed SHALL NOT.

#### Scenario: Home known only from another member's personal story
- **WHEN** the only story describing the subject's home is another member's `personal` story
- **THEN** the caller still receives the `no_home` question and no question names that home

#### Scenario: Object from a readable story
- **WHEN** a story the caller can read is the only one mentioning "the brass clock", which has no description
- **THEN** the caller receives an `object_untold` question naming the brass clock

#### Scenario: Suggested entity
- **WHEN** a residence is still suggested (no review mark) and is evidenced by one readable story
- **THEN** a reviewer receives a `home_thin` question about it

#### Scenario: Entity marked not right
- **WHEN** a reviewer disputes the identity of an object that had an `object_untold` question
- **THEN** that question is no longer returned to any member

### Requirement: House lens finds gaps in the home
Under the house lens the engine SHALL apply four rules: `no_home` when no visible place is a residence; `home_thin` for each visible residence evidenced by exactly one readable story; `object_untold` for each visible object evidenced by one readable story and having no description; `no_objects` when no object is visible. A gap question SHALL stop being returned once its gap is filled in the caller's view.

#### Scenario: A home is described
- **WHEN** a story naming the subject's residence is gathered and becomes visible to the caller
- **THEN** the caller no longer receives `no_home`, and receives `home_thin` for that residence

#### Scenario: A second story about the home
- **WHEN** a second readable story is gathered that evidences the same residence
- **THEN** the `home_thin` question for that residence is no longer returned

#### Scenario: No objects yet
- **WHEN** no object is visible to the caller
- **THEN** the caller receives the `no_objects` question

### Requirement: Starter questions for thin legacies
The engine SHALL include written starter questions after gap questions. Starters SHALL be ordered per member per day, so different members and different days see different orders without anything being stored. Starters with no lens SHALL be returned only when no lens is requested.

#### Scenario: New legacy
- **WHEN** a contributor reads questions for a legacy with no stories
- **THEN** the gap questions `no_home` and `no_objects` come first, followed by starter questions

#### Scenario: House lens requested
- **WHEN** a contributor reads questions with `lens=house`
- **THEN** only house gap questions and house starters are returned

#### Scenario: Next day
- **WHEN** the same member reads the same legacy's questions on two different days with nothing else changed
- **THEN** the gap questions are in the same order and the starters may be in a different order

### Requirement: Lens is chosen by the caller
The read SHALL accept an optional `lens`. The value `house` SHALL be accepted and any other value SHALL be refused as invalid. Every question SHALL state its lens.

#### Scenario: Unknown lens
- **WHEN** a contributor reads questions with `lens=map`
- **THEN** the request is refused as invalid and no questions are returned

### Requirement: Questions keep their identifiers
A question's identifier SHALL be the same across reads and for every member while its gap or starter exists, and SHALL NOT reveal which entity it concerns.

#### Scenario: Two members, same gap
- **WHEN** two contributors who can both see the brass clock read questions
- **THEN** the `object_untold` question about it has the same identifier for both

### Requirement: Gap questions come before starters in a fixed order
Gap questions SHALL be ordered by rule (`no_home`, `home_thin`, `object_untold`, `no_objects`), then by the most recently gathered entity first, then by name. Starters SHALL follow all gap questions.

#### Scenario: Two untold objects
- **WHEN** two untold objects are visible and one was gathered yesterday and the other last week
- **THEN** the question about yesterday's object comes first

### Requirement: A member can answer or put a question away
A contributor SHALL be able to record that they answered a question, optionally with a story they wrote for it, or that they put it away. An answered question SHALL NOT be returned to that member again. A question put away SHALL NOT be returned to that member for 30 days. The latest response SHALL replace an earlier one. Responses SHALL NOT change what other members receive, and SHALL NOT change the legacy's knowledge.

#### Scenario: Answered with a story
- **WHEN** a contributor records an answer to a question with a draft story they wrote in that legacy
- **THEN** that question is not returned to them again, and another contributor still receives it

#### Scenario: Put away
- **WHEN** a contributor puts a question away and reads questions the next day
- **THEN** that question is not returned

#### Scenario: Put away lapses
- **WHEN** 31 days have passed since a contributor put away a question whose gap still exists
- **THEN** that question is returned to them again

#### Scenario: Knowledge untouched
- **WHEN** a contributor answers or puts away a question
- **THEN** no entity, claim or review mark is created or changed, and no world change is recorded

### Requirement: Responses only for the caller's current questions
A response SHALL be accepted only for a question currently open for the caller. A story given with an answer SHALL be one the caller authored that belongs to the legacy. Members below `advocate` SHALL be refused.

#### Scenario: Unknown question
- **WHEN** a contributor records a response for an identifier that is not among their open questions
- **THEN** the request is refused as not found and nothing is recorded

#### Scenario: Someone else's story
- **WHEN** a contributor records an answer naming a story another member wrote
- **THEN** the request is refused as invalid and nothing is recorded

#### Scenario: Admirer responds
- **WHEN** an `admirer` records a response
- **THEN** the request is refused and nothing is recorded

### Requirement: A question can be talked through with the biographer
A contributor SHALL be able to start a biographer conversation from one of their open questions. The conversation SHALL belong to the legacy and begin with the question as the member's first message, the question SHALL be recorded as answered with that conversation, and the response SHALL identify the conversation. The biographer's opening reply SHALL be produced by the existing conversation seed path and its limits.

#### Scenario: Talking it through
- **WHEN** a contributor starts a conversation from the question "What was on Karen's kitchen table every morning?"
- **THEN** a biographer conversation for the legacy exists whose first message is that question, the response names it, and the question is no longer returned to that contributor

#### Scenario: Question no longer open
- **WHEN** a contributor starts a conversation from a question that is no longer open for them
- **THEN** the request is refused as not found and no conversation is created

### Requirement: Reading questions changes nothing and calls no model
Reading questions SHALL NOT record a world change, emit an event, write any row, or call a language model.

#### Scenario: Reading questions
- **WHEN** a contributor reads a legacy's questions
- **THEN** the legacy's change-log head is unchanged and no model request is made

### Requirement: Conditional question reads
The read SHALL return an entity tag that changes when the caller's view, the caller's responses or the starter order changes, and SHALL answer "not modified" when the caller's tag still matches. Responses SHALL be marked private and not cached without revalidation.

#### Scenario: Nothing changed
- **WHEN** a contributor repeats a questions read with the tag from the previous response and nothing has changed
- **THEN** the response is "not modified" with no body

#### Scenario: Caller put a question away
- **WHEN** a contributor puts a question away and repeats the read with the earlier tag
- **THEN** the response carries the new list and a new tag

### Requirement: Question responses follow the member's data
The data export SHALL include a `questions` section with each of the member's responses: question identifier, legacy, response, any story or conversation identifier, and time. Deleting the account SHALL remove the member's responses; deleting the legacy SHALL remove all responses for it; deleting a story or conversation SHALL keep the response without that reference.

#### Scenario: Export
- **WHEN** a member who has answered one question and put another away requests a data export
- **THEN** the export's `questions` section lists both responses

#### Scenario: Legacy deleted
- **WHEN** a legacy is deleted
- **THEN** no question responses for that legacy remain

### Requirement: Question operations are part of the published contract
The questions read, the response write and the conversation start SHALL appear in the World API's published document with stable operation names, marked experimental, and SHALL be available through the generated TypeScript client.

#### Scenario: Contract check
- **WHEN** the World API document is regenerated from the running code
- **THEN** it includes `listQuestions`, `respondToQuestion` and `startQuestionConversation`, each marked experimental, and matches the committed document

### Requirement: A question can be answered by a recording
A contributor SHALL be able to answer an open question by recording. The recording capture SHALL name the question. When the capture creates its draft and the question is still open for that member, the question SHALL be recorded as answered with that draft. This SHALL follow the same rules as any other answer: the response SHALL change nothing other members receive and nothing in the legacy's knowledge.

#### Scenario: Answered by recording
- **WHEN** a contributor records an answer to an open question and its draft is created
- **THEN** that question is not returned to them again, another contributor still receives it, and no world change is recorded for the response

#### Scenario: Question no longer open
- **WHEN** a recording capture names a question that is no longer open for the member when its draft is created
- **THEN** the draft is created and no response is recorded
