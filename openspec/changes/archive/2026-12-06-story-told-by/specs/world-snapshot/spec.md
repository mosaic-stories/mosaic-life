## MODIFIED Requirements

### Requirement: A member can read a legacy's world in one request
The World API SHALL return, in a single response for one legacy, the entities, claims, story summaries, people and referenced users the caller may see, together with the legacy's name, the caller's role and whether they can review, and a cursor marking the caller's position. Each story summary SHALL name its teller's person identifier, or none.

#### Scenario: Member reads the snapshot
- **WHEN** a member requests the snapshot of a legacy that has gathered knowledge
- **THEN** the response contains the entities, claims and story summaries that member may see, and a cursor

#### Scenario: Nothing gathered yet
- **WHEN** a member requests the snapshot of a legacy with no stories
- **THEN** the response contains empty collections and a cursor

#### Scenario: Non-member requests the snapshot
- **WHEN** a signed-in user who is not a member requests a legacy's snapshot
- **THEN** the request is refused and the response contains no entities, claims, stories, people or users

#### Scenario: Story with a teller
- **WHEN** a member requests the snapshot of a legacy with a readable story told by Rose Walsh
- **THEN** that story's summary names Rose Walsh's person identifier as its teller

### Requirement: The snapshot resolves its own references
Every entity a returned claim names, every story a returned claim lists as evidence, every person a returned story names as teller, and every user a returned item refers to SHALL be present in the same response. Each person SHALL carry its display name, its kind (`subject`, `member` or `person`) and, for a member, their user identifier. The legacy's subject SHALL be identified once a returned claim refers to it. A person SHALL appear only when a returned story names them.

#### Scenario: Relationship claim
- **WHEN** the snapshot contains a claim that a person is family of the legacy's subject
- **THEN** both the person and the subject are in the entity collection and the legacy header names the subject's identifier

#### Scenario: Confirmed claim
- **WHEN** the snapshot contains a claim confirmed by a member
- **THEN** that member's identifier and name are in the user collection

#### Scenario: Teller resolved
- **WHEN** the snapshot contains a story told by a member
- **THEN** the people collection holds that member's person with kind `member` and their user identifier

#### Scenario: Teller of an unreadable story
- **WHEN** Rose Walsh is named only on another member's `personal` story
- **THEN** she is absent from the caller's people collection

### Requirement: Changes are recorded with the change itself
A change that affects a legacy's snapshot SHALL become visible to sync in the same step that makes it visible to reads. A write that fails SHALL leave no trace in later sync responses. Setting, changing or clearing a story's teller, and a change to a named person's display name, SHALL each be such a change.

#### Scenario: Review mark then sync
- **WHEN** a reviewer confirms a claim and then syncs from the cursor they held
- **THEN** the response contains that claim with status `confirmed` and their mark

#### Scenario: Knowledge gathered after a save
- **WHEN** gathering completes for a newly saved story and a member who can read it syncs
- **THEN** the response contains the entities and claims gathered from that story

#### Scenario: Failed write
- **WHEN** a write to a story fails and is rolled back
- **THEN** a later sync reports no change for that story

#### Scenario: Teller removed
- **WHEN** a named member removes their name from a story and another member who can read it syncs
- **THEN** the response contains that story's summary with no teller
