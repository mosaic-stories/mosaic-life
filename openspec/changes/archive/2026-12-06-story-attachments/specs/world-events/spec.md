## MODIFIED Requirements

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
