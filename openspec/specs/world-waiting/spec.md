# world-waiting Specification

## Purpose

The World API read that tells a member what is waiting for them in one legacy, starting with gathered details no one has reviewed, so an app can invite the member without downloading the legacy's whole world.

## Requirements

### Requirement: A member can ask what is waiting in a legacy
The World API SHALL offer a read for one legacy that returns whether the caller may review, how many gathered details are waiting, the time the newest of them was gathered, and the identifier, kind and name of up to three of them, newest first. A detail is waiting when no member's review mark stands on it.

#### Scenario: Reviewer asks
- **WHEN** an `advocate` asks what is waiting in a legacy with four details no one has reviewed
- **THEN** the response says they may review, gives four as the number, and names the three gathered most recently

#### Scenario: Everything has been reviewed
- **WHEN** a reviewer asks about a legacy in which every detail carries a member's mark
- **THEN** the response gives zero, no names and no time

#### Scenario: Legacy with no stories
- **WHEN** a member asks about a legacy with no stories
- **THEN** the response gives zero and no names

### Requirement: Only reviewers are told what is waiting
For a member who is not allowed to review, the read SHALL report that they cannot review, zero details and no names. A caller who is not signed in SHALL be refused with 401, and a signed-in caller who is not a member with 403, the same answer as for a legacy that does not exist.

#### Scenario: Admirer asks
- **WHEN** an `admirer` asks about a legacy that has details no one has reviewed
- **THEN** the response says they cannot review, gives zero and names nothing

#### Scenario: Non-member asks
- **WHEN** a signed-in user who is not a member asks about a legacy
- **THEN** the request is refused with 403 and the response names nothing

#### Scenario: Not signed in
- **WHEN** a client without a session asks
- **THEN** the response is 401

### Requirement: Waiting follows knowledge visibility
A detail SHALL be counted or named only when `legacy-knowledge` would return its identity to the caller with status `proposed`. The legacy's own subject SHALL never be counted. Details whose identity is `confirmed` or `disputed` SHALL NOT be counted.

#### Scenario: Detail from another member's personal story
- **WHEN** a detail is evidenced only by another member's `personal` story
- **THEN** it is neither counted nor named for the caller

#### Scenario: Detail from another author's draft
- **WHEN** a detail is evidenced only by another author's draft story
- **THEN** it is neither counted nor named for the caller

#### Scenario: Mixed evidence
- **WHEN** a detail is evidenced by one story the caller can read and one the caller cannot
- **THEN** it is counted once

#### Scenario: Detail marked not right
- **WHEN** a member has marked a detail as not right
- **THEN** it is not counted for any caller

#### Scenario: The legacy's subject
- **WHEN** the legacy's subject appears in relationship facts gathered from stories
- **THEN** the subject is not counted as a waiting detail

### Requirement: The read agrees with the snapshot
The number of waiting details SHALL equal the number of entities, other than the legacy's subject, whose identity claim has status `proposed` in the snapshot the same caller would receive at that moment. Every named detail SHALL be one of those entities.

#### Scenario: Compared at the same moment
- **WHEN** a reviewer reads the snapshot and asks what is waiting with nothing changing in between
- **THEN** the number equals the count of non-subject entities with a `proposed` identity claim in the snapshot, and each named detail is among them

#### Scenario: After a review
- **WHEN** a reviewer confirms a waiting detail and asks again
- **THEN** the number is one lower and that detail is no longer named

### Requirement: Hidden changes do not alter the read
A change the caller cannot see SHALL NOT alter anything in the response.

#### Scenario: Another member saves a personal story
- **WHEN** another member saves a `personal` story that produces new details, and the caller asks before and after
- **THEN** the two responses are identical

### Requirement: The read changes nothing
Asking what is waiting SHALL NOT change anything a member can see, and SHALL NOT cause a sync response to report a change or an event to be sent to any member.

#### Scenario: Sync after asking
- **WHEN** a member holds a snapshot cursor, asks what is waiting, and then syncs from that cursor with nothing else happening
- **THEN** the sync reports no changed items

#### Scenario: Open stream
- **WHEN** a member has an event stream open for a legacy and any member asks what is waiting in it
- **THEN** no event is sent on the stream

### Requirement: The read is part of the published contract
The operation SHALL appear in the World API document with a stable name and the experimental marking, and the generated client SHALL carry its request and response types.

#### Scenario: Document generated
- **WHEN** the World API document is generated
- **THEN** it lists the operation with its name and the experimental marking, under `/api/world/v1`
