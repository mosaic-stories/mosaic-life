# world-events Specification

## Purpose

The per-legacy change stream: which events exist, who receives them, how a client resumes, and the limits that protect the service.

## Requirements

### Requirement: Members can subscribe to a legacy's changes
The World API SHALL offer members a Server-Sent Events stream for one legacy. Callers who are not signed in or are not members SHALL be refused before any event is sent.

#### Scenario: Member opens a stream
- **WHEN** a member opens the event stream for their legacy
- **THEN** the connection is accepted as an event stream

#### Scenario: Non-member opens a stream
- **WHEN** a signed-in user who is not a member opens the event stream
- **THEN** the request is refused and no event is delivered

### Requirement: Events describe only what the subscriber can see
An event that names a story, a claim, a media item or an app-state document SHALL be delivered to a subscriber only when that subscriber may read the item named. When a subscriber's view changed in a way no visible item describes, the stream SHALL deliver a `sync` event that names nothing. When a subscriber's view did not change, the stream SHALL deliver nothing.

#### Scenario: Another member confirms a claim
- **WHEN** a member confirms a claim that a subscribed member can see
- **THEN** the subscriber receives a `claim.confirmed` event naming that claim

#### Scenario: A story is published
- **WHEN** a member publishes a story that a subscribed member can read
- **THEN** the subscriber receives a `story.created` event naming that story

#### Scenario: Another member saves a personal story
- **WHEN** a member saves a `personal` story while another member is subscribed
- **THEN** the subscriber receives no event

#### Scenario: A story leaves the subscriber's view
- **WHEN** the author changes a story a subscriber could read to `personal`
- **THEN** the subscriber receives a `sync` event that names no item

#### Scenario: Suggested claims and an admirer
- **WHEN** gathering produces new `proposed` claims while an `admirer` is subscribed
- **THEN** the `admirer` receives no event

#### Scenario: A photo is added to the gallery
- **WHEN** a member confirms a photo uploaded to a legacy's gallery while another member is subscribed
- **THEN** the subscriber receives a `media.created` event naming that photo

#### Scenario: A photo is attached to a readable story
- **WHEN** an author attaches a photo to a published story a subscriber can read
- **THEN** the subscriber receives a `story.updated` event naming that story

#### Scenario: A photo is attached to a draft
- **WHEN** an author attaches a photo to their draft while another member is subscribed
- **THEN** that subscriber receives no event

### Requirement: Streams resume
Every event SHALL carry a position. A client that reconnects and presents the last position it received SHALL be told if its view changed while it was away.

#### Scenario: Reconnect after missing a change
- **WHEN** a subscriber's connection drops, a claim they can see is confirmed, and they reconnect with their last position
- **THEN** they receive an event reporting the change without having to reload the snapshot first

#### Scenario: Reconnect with nothing missed
- **WHEN** a subscriber reconnects with their last position and their view has not changed
- **THEN** they receive no event

### Requirement: Streams stay healthy
An idle stream SHALL send a keep-alive at least every 30 seconds. The service SHALL end each stream after a bounded lifetime with a hint to reconnect, and a client that reconnects SHALL lose no change.

#### Scenario: Idle stream
- **WHEN** a stream is open and nothing changes for a minute
- **THEN** the client has received at least one keep-alive and the connection is still open

#### Scenario: Stream reaches its lifetime
- **WHEN** a stream has been open for the maximum lifetime
- **THEN** the service closes it, and the reconnecting client resumes from its last position

### Requirement: Access is re-checked while a stream is open
A member removed from a legacy SHALL stop receiving its events, and SHALL be refused on reconnect. A session that has been revoked SHALL NOT be able to reconnect.

#### Scenario: Member removed during a stream
- **WHEN** an admin removes a member who has a stream open
- **THEN** the stream is closed and a reconnect attempt is refused

#### Scenario: Role lowered during a stream
- **WHEN** a subscriber's role changes from `advocate` to `admirer`
- **THEN** they receive a `sync` event and later events follow the `admirer` rules

### Requirement: Streams are limited
The service SHALL limit the number of streams one user may hold and the number it serves in total. A request over a limit SHALL be refused with 429, and other requests SHALL be unaffected.

#### Scenario: Too many streams for one user
- **WHEN** a user who already holds the maximum number of streams opens another
- **THEN** the new request is refused with 429 and the existing streams continue

### Requirement: Streams can be turned off
An operator SHALL be able to disable the event stream without affecting any other World API operation.

#### Scenario: Streams disabled
- **WHEN** the event stream is disabled and a member opens one
- **THEN** the request is refused with 503, and snapshot, sync and review requests succeed as before
