# world-snapshot Specification

## Purpose

The World API's whole-legacy read: what a snapshot contains, who sees what, conditional requests, incremental sync, and the rule that hidden changes are never signalled.

## Requirements

### Requirement: A member can read a legacy's world in one request
The World API SHALL return, in a single response for one legacy, the entities, claims, story summaries and referenced users the caller may see, together with the legacy's name, the caller's role and whether they can review, and a cursor marking the caller's position.

#### Scenario: Member reads the snapshot
- **WHEN** a member requests the snapshot of a legacy that has gathered knowledge
- **THEN** the response contains the entities, claims and story summaries that member may see, and a cursor

#### Scenario: Nothing gathered yet
- **WHEN** a member requests the snapshot of a legacy with no stories
- **THEN** the response contains empty collections and a cursor

#### Scenario: Non-member requests the snapshot
- **WHEN** a signed-in user who is not a member requests a legacy's snapshot
- **THEN** the request is refused and the response contains no entities, claims, stories or users

### Requirement: Snapshot visibility follows knowledge and story rules
A claim SHALL appear in the snapshot only when `legacy-knowledge` would return it to the caller. An entity SHALL appear only when a returned claim names it as subject or object. A story summary SHALL appear only when `story-access` lets the caller read that story. Evidence lists SHALL name only stories the caller can read.

#### Scenario: Claim from another member's personal story
- **WHEN** a claim is evidenced only by another member's `personal` story
- **THEN** the claim, its entity and that story are absent from the caller's snapshot

#### Scenario: Admirer reads the snapshot
- **WHEN** an `admirer` requests the snapshot
- **THEN** every claim in it has status `confirmed`

#### Scenario: Another author's draft
- **WHEN** a legacy has a draft story by another author
- **THEN** the caller's snapshot contains neither that story nor any claim evidenced only by it

### Requirement: The snapshot resolves its own references
Every entity a returned claim names, every story a returned claim lists as evidence, and every user a returned item refers to SHALL be present in the same response. The legacy's subject SHALL be identified once a returned claim refers to it.

#### Scenario: Relationship claim
- **WHEN** the snapshot contains a claim that a person is family of the legacy's subject
- **THEN** both the person and the subject are in the entity collection and the legacy header names the subject's identifier

#### Scenario: Confirmed claim
- **WHEN** the snapshot contains a claim confirmed by a member
- **THEN** that member's identifier and name are in the user collection

### Requirement: Disputed claims are returned only on request and only to reviewers
The snapshot SHALL leave out `disputed` claims unless the caller asks for them and is allowed to review. Every returned claim SHALL state its status.

#### Scenario: Default snapshot for a reviewer
- **WHEN** an `advocate` requests the snapshot without asking for disputed claims
- **THEN** no claim in the response has status `disputed`

#### Scenario: Reviewer asks for disputed claims
- **WHEN** an `advocate` requests the snapshot and asks for disputed claims
- **THEN** disputed claims they can see are included and labelled `disputed`

#### Scenario: Admirer asks for disputed claims
- **WHEN** an `admirer` requests the snapshot and asks for disputed claims
- **THEN** the response contains `confirmed` claims only

### Requirement: Conditional snapshot requests
A snapshot response SHALL carry an entity tag. A request that presents the tag of the view the caller already holds SHALL be answered with 304 and no body when that view is unchanged.

#### Scenario: Nothing changed
- **WHEN** a member repeats a snapshot request with the tag from their previous response and nothing they can see has changed
- **THEN** the response is 304 with no body

#### Scenario: A visible change
- **WHEN** a claim the member can see is confirmed and the member repeats the request with their old tag
- **THEN** the response is 200 with the updated snapshot and a different tag

### Requirement: Incremental sync
A caller who presents a cursor from an earlier response SHALL receive the current form of each visible item that changed after that cursor, the complete list of identifiers currently visible to them, and a new cursor. Applying that response to the earlier state SHALL produce the same collections as a fresh full snapshot.

#### Scenario: A story is added
- **WHEN** a member holds a snapshot, another member publishes a story the first can read, and the first syncs from their cursor
- **THEN** the response contains that story's summary and the entities and claims gathered from it, and no unchanged items

#### Scenario: Something leaves the caller's view
- **WHEN** a story the member could read is deleted and the member syncs from their cursor
- **THEN** the identifiers of that story and of claims evidenced only by it are missing from the list of visible identifiers

#### Scenario: Nothing changed
- **WHEN** a member syncs from their cursor and nothing they can see has changed
- **THEN** the response contains no changed items and the same visible identifiers as before

#### Scenario: Sync equals a full read
- **WHEN** a client applies a sync response to the snapshot it held
- **THEN** its entities, claims, stories and users equal those of a full snapshot requested at the same moment

### Requirement: Sync falls back to a full snapshot
When a cursor cannot be honored, the response SHALL be a full snapshot marked as such, not an error. This applies to a cursor that is unreadable, was issued to another user or for another legacy, is older than the retained change history, or predates a change to the caller's own membership.

#### Scenario: Unreadable cursor
- **WHEN** a member syncs with a cursor that is not one the service issued
- **THEN** the response is a full snapshot marked as full

#### Scenario: Role changed since the cursor
- **WHEN** a member's role changes from `admirer` to `advocate` and they sync from an older cursor
- **THEN** the response is a full snapshot that includes the `proposed` claims they can now see

### Requirement: Hidden changes are never signalled
A change the caller cannot see SHALL NOT alter anything the caller can observe: not the snapshot body, not the entity tag, not a sync response. A cursor SHALL NOT expose a count of changes.

#### Scenario: Another member saves a personal story
- **WHEN** another member saves a `personal` story that produces new claims, and the caller repeats a conditional request and a sync
- **THEN** the conditional request answers 304 and the sync contains no changed items and the same visible identifiers as before

#### Scenario: Cursors cannot be compared
- **WHEN** a caller compares two cursors issued before and after changes they cannot see
- **THEN** nothing in the cursors tells them whether or how many changes occurred

### Requirement: Changes are recorded with the change itself
A change that affects a legacy's snapshot SHALL become visible to sync in the same step that makes it visible to reads. A write that fails SHALL leave no trace in later sync responses.

#### Scenario: Review mark then sync
- **WHEN** a reviewer confirms a claim and then syncs from the cursor they held
- **THEN** the response contains that claim with status `confirmed` and their mark

#### Scenario: Knowledge gathered after a save
- **WHEN** gathering completes for a newly saved story and a member who can read it syncs
- **THEN** the response contains the entities and claims gathered from that story

#### Scenario: Failed write
- **WHEN** a write to a story fails and is rolled back
- **THEN** a later sync reports no change for that story
