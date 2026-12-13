## ADDED Requirements

### Requirement: Saying it out loud
Each question card SHALL offer "Say it out loud" beside "Write about it" and "Talk it through". It SHALL open the recorder for the card's legacy with the question shown above it, writing nothing until the member keeps a recording. The recording capture SHALL name the question, so the answer is recorded when the draft is made. If the member leaves without keeping a recording, nothing SHALL be recorded and the question SHALL still be offered.

#### Scenario: Member says it out loud
- **WHEN** a member chooses "Say it out loud" on "What was on Karen's kitchen table every morning?", records a minute and keeps it
- **THEN** the recording uploads, a draft beginning with the question is made from it, and the question is no longer offered to the member

#### Scenario: Member changes their mind
- **WHEN** a member chooses "Say it out loud" and leaves the recorder without keeping a recording
- **THEN** nothing is uploaded or recorded, and the question is still offered
