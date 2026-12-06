# media-access Specification

## Purpose

Who may read, change and delete a media item, the single decision every surface shares, and what happens to a member's files when they leave or when access is withdrawn.

## Requirements

### Requirement: Who may read a media item
A confirmed media item SHALL be readable by a signed-in user when at least one of these holds:
- the user owns it
- the user is a non-pending member of a legacy whose gallery holds it
- its owner attached it to a story that the user may read under `story-access`, drafts included

No other relationship SHALL grant read access. A user who may not read a media item SHALL receive 404 for it on every surface, so its existence is not disclosed.

#### Scenario: Gallery member
- **WHEN** a non-pending member of a legacy whose gallery holds a photo requests that photo
- **THEN** the photo is returned

#### Scenario: Member of two associated legacies
- **WHEN** a photo is in the galleries of legacies A and B and a member of both requests it
- **THEN** the photo is returned

#### Scenario: Recording on an author-only draft
- **WHEN** a member of the story's legacy requests a media item that is attached only to another member's draft and is in no gallery
- **THEN** the response is 404

#### Scenario: Photo on a private story
- **WHEN** a member of the story's legacy requests a photo that is in no gallery and that the author attached to their published `private` story
- **THEN** the photo is returned

#### Scenario: Story becomes personal
- **WHEN** the author changes that story to `personal` and the member requests the photo again
- **THEN** the response is 404

#### Scenario: Shared through a legacy link
- **WHEN** a member of legacy A requests a photo that is in no gallery and is attached to a story in linked legacy B that is shared with A
- **THEN** the photo is returned

### Requirement: Every surface uses the same media decision
For a given user and media item, the read decision SHALL be the same on the media detail and content routes, media lists, story attachment lists, the World snapshot, World media operations, and the event stream. No surface SHALL show a media item another surface refuses.

#### Scenario: Listed media can be opened
- **WHEN** a media item appears in any list or snapshot returned to a user
- **THEN** a request by that user for its content succeeds

#### Scenario: Refused media never listed
- **WHEN** a user may not read a media item
- **THEN** it is absent from every list, snapshot, attachment list and event delivered to that user

### Requirement: Reading a media item grants no right to change it
Changing a media item's caption, date, place, era, tags or people SHALL require being its owner or a non-pending member of a legacy whose gallery holds it. Deleting it SHALL require being its owner. Read access gained through a story SHALL NOT grant any change.

#### Scenario: Reader through a story edits the caption
- **WHEN** a member who can read a photo only because it is attached to a story they can read changes its caption
- **THEN** the request is refused and the photo is unchanged

### Requirement: A member's files leave with their account
Deleting an account SHALL remove from storage the files of every media item the account owned, in addition to removing the media records. The deletion transaction SHALL retain durable cleanup work for each storage key. A storage failure SHALL leave cleanup pending for retry after restart while new application reads remain denied.

#### Scenario: Account deleted
- **WHEN** a member with two uploaded photos deletes their account
- **THEN** neither photo's record exists, and neither photo's file can be fetched from storage

#### Scenario: Interrupted storage cleanup
- **WHEN** the database deletion commits and the process stops before object removal
- **THEN** cleanup can resume after restart without recovering the deleted account or exposing its files

### Requirement: Withdrawal bounds new downloads
A media read or download-link request SHALL check current grants. After withdrawal of the final grant the service SHALL immediately deny new reads and link issuance. An issued media download URL SHALL expire within five minutes of issuance.

#### Scenario: Reader loses their final grant
- **WHEN** a reader obtains a download link and the owner then takes the story private
- **THEN** a fresh application request is denied immediately and a new storage request with the old link fails by its five-minute expiry

### Requirement: The export includes media in full
A member's data export SHALL include, for each media item they own, its caption, date, place, era and legacy associations, and a link from which the original file can be downloaded while the account exists. It SHALL list the attachments of each story they authored, with role, position and range.

#### Scenario: Export with an attached photo
- **WHEN** a member who attached their own photo to their story requests an export
- **THEN** the export lists the photo with its details and a download link, and lists the attachment under that story
