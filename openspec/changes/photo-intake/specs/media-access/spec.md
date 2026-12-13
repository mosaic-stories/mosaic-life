## MODIFIED Requirements

### Requirement: Who may read a media item
A confirmed media item SHALL be readable by a signed-in user when at least one of these holds:
- the user owns it
- the user is a non-pending member of a legacy whose gallery holds it
- its owner attached it to a story that the user may read under `story-access`, drafts included

No other relationship SHALL grant read access. An attachment made by someone other than the media item's owner SHALL NOT grant read access. Until an image has been prepared under `photo-intake`, only its owner SHALL read it. A user who may not read a media item SHALL receive 404 for it on every surface, so its existence is not disclosed.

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

#### Scenario: Another member's attachment grants nothing
- **WHEN** a reader of a story requests a gallery photo that the story's author attached but does not own, and the reader is not a member of a legacy whose gallery holds it
- **THEN** the response is 404

#### Scenario: Image not yet prepared
- **WHEN** a gallery member requests an image another member uploaded that has not yet been prepared
- **THEN** the response is 404, and the uploader can still read it
