## RENAMED Requirements

- FROM: `### Requirement: Only the author attaches, and only their own confirmed media`
- TO: `### Requirement: Only the author attaches, their own media or a gallery photo`

## MODIFIED Requirements

### Requirement: Only the author attaches, their own media or a gallery photo
Attaching, detaching and changing an attachment SHALL follow the story write rule in `story-access`: only the author may do it, and a non-author writing to another author's draft SHALL receive 404. The media item SHALL be confirmed and SHALL be either owned by the author, or a prepared image in the gallery of one of the story's legacies that the author may read. A media item owned by someone else SHALL be attached only with role `illustration`, and SHALL NOT be a recording or a captured page. Attaching SHALL NOT add the media item to any legacy's gallery.

#### Scenario: A member attaches to another member's story
- **WHEN** a member who is not the author attaches a photo to a published story they can read
- **THEN** the request is refused with 403 and the story's attachments are unchanged

#### Scenario: Attaching another member's gallery photo
- **WHEN** the author of a story in Karen's legacy attaches a photo that another member placed in Karen's gallery
- **THEN** the photo is attached as an illustration, and it stays owned by the member who uploaded it

#### Scenario: Attaching someone else's photo from outside the story's galleries
- **WHEN** the author attaches a photo owned by another member that is in no gallery of the story's legacies
- **THEN** the request is rejected with 422 and nothing is attached

#### Scenario: Someone else's photo as a source
- **WHEN** the author attaches another member's gallery photo with role `source`
- **THEN** the request is rejected with 422 and nothing is attached

#### Scenario: Attaching an unconfirmed upload
- **WHEN** the author attaches a media item whose upload was never confirmed
- **THEN** the request is rejected with 422 and nothing is attached

#### Scenario: Attaching does not publish to the gallery
- **WHEN** the author uploads a photo for a story and attaches it
- **THEN** the photo is not in any legacy's gallery

## ADDED Requirements

### Requirement: Another member's gallery photo on a story grants nothing
A media item attached by someone other than its owner SHALL NOT make it readable to anyone. A reader of the story who may not read the photo under `media-access` SHALL see no trace of the attachment. The author's audience preview SHALL name, for such a photo, the galleries that already hold it, and SHALL say that only their members can see it. Such an attachment SHALL count for the story as the photo's telling wherever the photo is visible.

#### Scenario: Reader outside the gallery
- **WHEN** a story in Karen's legacy shared through a link with Pat's legacy carries a photo another member placed in Karen's gallery, and a member of Pat's legacy only reads the story
- **THEN** that reader sees the story without the photo and cannot fetch the photo

#### Scenario: Gallery member reads the story
- **WHEN** a member of Karen's legacy reads the same story
- **THEN** the photo is shown on the story

#### Scenario: Preview names the gallery
- **WHEN** the author previews sharing a story that carries another member's gallery photo
- **THEN** the preview names Karen's gallery for that photo and says only its members can see it

### Requirement: A photo's owner keeps control of it on other members' stories
The owner of a media item SHALL be able to detach it from any story they can read. Deleting a media item SHALL remove every attachment of it. An author's data export SHALL list another member's photo on their story by reference, without its file.

#### Scenario: Owner detaches their photo
- **WHEN** the owner of a gallery photo detaches it from another member's published story they can read
- **THEN** the photo is no longer on that story and stays in the gallery

#### Scenario: Owner deletes the photo
- **WHEN** the owner deletes a gallery photo that other members attached to their stories, including drafts the owner cannot read
- **THEN** the photo is gone from every story, and each story is otherwise unchanged

#### Scenario: Author exports
- **WHEN** the author of a story carrying another member's gallery photo exports their data
- **THEN** the export lists the photo on the story by identifier and does not include the photo's file
