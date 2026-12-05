## ADDED Requirements

### Requirement: A story can carry attached media
A story SHALL have an ordered list of attached media items, each attached at most once. Each attachment SHALL have a role, `source` or `illustration`, a position, and an optional range. A range SHALL be either a span of milliseconds (`start_ms` before `end_ms`, both zero or more) or one page number (one or more). A story SHALL hold at most 50 attachments.

#### Scenario: Attaching a photo
- **WHEN** the author attaches a confirmed photo they own to their story as an `illustration`
- **THEN** the story's attachments list that photo with role `illustration` after any earlier attachments

#### Scenario: Attaching the same media twice
- **WHEN** the author attaches a media item that is already attached to the story, with a different role
- **THEN** the story still has one attachment for that media item, now with the new role

#### Scenario: Malformed range
- **WHEN** a client attaches media with a range whose `end_ms` is before its `start_ms`
- **THEN** the request is rejected with 422 and nothing is attached

#### Scenario: Too many attachments
- **WHEN** a story already has 50 attachments and the author attaches another
- **THEN** the request is rejected with 422 and the story's attachments are unchanged

### Requirement: Only the author attaches, and only their own confirmed media
Attaching, detaching and changing an attachment SHALL follow the story write rule in `story-access`: only the author may do it, and a non-author writing to another author's draft SHALL receive 404. The media item SHALL be owned by the author and SHALL be confirmed. Attaching SHALL NOT add the media item to any legacy's gallery.

#### Scenario: A member attaches to another member's story
- **WHEN** a member who is not the author attaches a photo to a published story they can read
- **THEN** the request is refused with 403 and the story's attachments are unchanged

#### Scenario: Attaching someone else's photo
- **WHEN** the author attaches a photo owned by another member
- **THEN** the request is rejected with 422 and nothing is attached

#### Scenario: Attaching an unconfirmed upload
- **WHEN** the author attaches a media item whose upload was never confirmed
- **THEN** the request is rejected with 422 and nothing is attached

#### Scenario: Attaching does not publish to the gallery
- **WHEN** the author uploads a photo for a story and attaches it
- **THEN** the photo is not in any legacy's gallery

### Requirement: Attachments are shown only as far as the viewer may read the media
Wherever a story's attachments are listed, an attachment SHALL appear only when the viewer may read its media item under `media-access`. A viewer who may read the story but not a media item on it SHALL see no trace of that attachment.

#### Scenario: Reader of a private story
- **WHEN** a member who can read a `private` story lists its attachments
- **THEN** every photo its author attached is listed

#### Scenario: Gallery photo attached to a personal story
- **WHEN** the author attaches a photo from a legacy's gallery to their `personal` story and another member of that legacy lists the gallery
- **THEN** the photo is still in the gallery for that member, and nothing tells that member it is attached to a story

### Requirement: Attaching works through the World API
The World API SHALL let a member upload a media item for a legacy, confirm the upload, attach and detach it on a story in that legacy, list a story's attachments, and fetch the content of a media item they may read. These operations SHALL be named and marked experimental in the published document. They SHALL require role `advocate` or higher for writes, and SHALL be enough for a client that is not a browser to attach a photo to a story.

#### Scenario: A client attaches a photo
- **WHEN** a client signed in as an `advocate` requests an upload, puts the file to the returned address, confirms it, and attaches it to their own story
- **THEN** listing that story's attachments returns the photo with a content address the client can fetch

#### Scenario: An admirer requests an upload
- **WHEN** an `admirer` requests an upload through the World API
- **THEN** the request is refused with 403

#### Scenario: Content of media outside the legacy
- **WHEN** a member fetches, through one legacy, the content of a media item that is neither in that legacy's gallery nor attached to a story of that legacy
- **THEN** the response is 404

### Requirement: Deleting a story leaves its media with the owner
Deleting a story SHALL remove its attachments and SHALL NOT delete any attached media item. Each media item SHALL remain with its owner, readable by the owner and through any gallery or other story that still holds it.

#### Scenario: Story deleted
- **WHEN** the author deletes a story with an attached photo that is in no gallery
- **THEN** the story and its attachments are gone, and the photo remains among the author's own media, readable only by them

### Requirement: Upload origin is private
Every World upload SHALL record its originating legacy and uploader independently of gallery sharing. Only the uploader in that origin may confirm it. An upload for a story or capture SHALL start outside the gallery.

#### Scenario: Same uploader belongs to two legacies
- **WHEN** the uploader starts a private upload in A and tries to confirm through B
- **THEN** confirmation through B is refused, confirmation through A succeeds, and neither gallery lists the upload
