## MODIFIED Requirements

### Requirement: A member can read a legacy's world in one request
The World API SHALL return, in a single response for one legacy, the entities, claims, story summaries with their attachments, media items and referenced users the caller may see, together with the legacy's name, the caller's role and whether they can review, and a cursor marking the caller's position.

#### Scenario: Member reads the snapshot
- **WHEN** a member requests the snapshot of a legacy that has gathered knowledge
- **THEN** the response contains the entities, claims, story summaries and media that member may see, and a cursor

#### Scenario: Nothing gathered yet
- **WHEN** a member requests the snapshot of a legacy with no stories
- **THEN** the response contains empty collections and a cursor

#### Scenario: Non-member requests the snapshot
- **WHEN** a signed-in user who is not a member requests a legacy's snapshot
- **THEN** the request is refused and the response contains no entities, claims, stories, media or users

### Requirement: Snapshot visibility follows knowledge and story rules
A claim SHALL appear in the snapshot only when `legacy-knowledge` would return it to the caller. An entity SHALL appear only when a returned claim names it as subject or object. A story summary SHALL appear only when `story-access` lets the caller read that story. Evidence lists SHALL name only stories the caller can read. A media item SHALL appear only when `media-access` lets the caller read it and it is either in this legacy's gallery or attached to a returned story. A story summary's attachments SHALL name only media items in the same response.

#### Scenario: Claim from another member's personal story
- **WHEN** a claim is evidenced only by another member's `personal` story
- **THEN** the claim, its entity and that story are absent from the caller's snapshot

#### Scenario: Admirer reads the snapshot
- **WHEN** an `admirer` requests the snapshot
- **THEN** every claim in it has status `confirmed`

#### Scenario: Another author's draft
- **WHEN** a legacy has a draft story by another author
- **THEN** the caller's snapshot contains neither that story nor any claim evidenced only by it

#### Scenario: Source on another author's draft
- **WHEN** another author's draft has an attached photo that is in no gallery
- **THEN** the caller's snapshot contains neither the draft nor the photo

#### Scenario: Attachments limited to readable stories and media
- **WHEN** a legacy has a published `private` story the caller can read with an attached photo, and another member's `personal` story whose attached photo is in no gallery
- **THEN** the snapshot lists the readable story with its photo, and neither the `personal` story, nor its attachment, nor its photo appears anywhere in the snapshot

#### Scenario: Gallery photo
- **WHEN** a member reads the snapshot of a legacy whose gallery holds a confirmed photo
- **THEN** the photo is in the media collection, marked as in the gallery

### Requirement: The snapshot resolves its own references
Every entity a returned claim names, every story a returned claim lists as evidence, every media item a returned story lists as attached, and every user a returned item refers to (including each media item's owner) SHALL be present in the same response. The legacy's subject SHALL be identified once a returned claim refers to it. A media item SHALL carry a stable content address for the World API, not a signed storage address, so that an unchanged item reads the same in every response.

#### Scenario: Relationship claim
- **WHEN** the snapshot contains a claim that a person is family of the legacy's subject
- **THEN** both the person and the subject are in the entity collection and the legacy header names the subject's identifier

#### Scenario: Confirmed claim
- **WHEN** the snapshot contains a claim confirmed by a member
- **THEN** that member's identifier and name are in the user collection

#### Scenario: Story with an attached photo
- **WHEN** the snapshot contains a story with an attached photo
- **THEN** the photo is in the media collection and its owner is in the user collection

#### Scenario: Repeated read
- **WHEN** a member reads the snapshot twice with nothing changed in between
- **THEN** both responses carry the same content address for each media item, and a conditional repeat answers 304

## ADDED Requirements

### Requirement: Media and attachments sync like other items
Attaching or detaching media, and adding, changing or removing a media item the caller can see, SHALL appear in incremental sync: a changed story summary carries its current attachments, a changed media item its current form, and the list of visible identifiers includes media. A media or attachment change the caller cannot see SHALL NOT alter the caller's snapshot body, entity tag or sync response.

#### Scenario: Photo attached to a readable story
- **WHEN** an author attaches a photo to a published story a member can read, and that member syncs from their cursor
- **THEN** the response contains the story summary with the new attachment and the photo

#### Scenario: Photo detached
- **WHEN** the author detaches the only story attachment of a photo that is in no gallery, and a member who could see it syncs
- **THEN** the photo's identifier is missing from the visible identifiers

#### Scenario: Photo attached to another member's personal story
- **WHEN** another member attaches a photo to their `personal` story, and the caller repeats a conditional request and a sync
- **THEN** the conditional request answers 304 and the sync contains no changed items
