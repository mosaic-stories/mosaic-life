## ADDED Requirements

### Requirement: The owner can add a photo to a gallery
The owner of a confirmed, prepared photo SHALL be able to add it to the gallery of a legacy they belong to as a non-pending member, whether or not the photo is attached to a story. Nothing else SHALL add a photo to a gallery: attaching a photo to a story, or writing a story that shows it, SHALL NOT. A capture source SHALL NOT be added. Anyone other than the owner SHALL be refused, and adding a photo already in that gallery SHALL change nothing.

#### Scenario: Adding a story photo to a gallery
- **WHEN** the owner of a photo attached to their story adds it to the gallery of a legacy they belong to
- **THEN** the photo is in that legacy's gallery for its members, and the story still carries it

#### Scenario: Attaching does not add
- **WHEN** an author attaches their own photo to a story
- **THEN** the photo is in no gallery

#### Scenario: Not the owner
- **WHEN** a member who is not the photo's owner tries to add it to a gallery, including the author of a story that carries it
- **THEN** the request is refused and the photo's galleries are unchanged

#### Scenario: Not a member
- **WHEN** the owner tries to add a photo to a legacy they do not belong to, or belong to only as a pending member
- **THEN** the request is refused and nothing changes

#### Scenario: Still being prepared
- **WHEN** the owner tries to add a photo whose location removal has not finished
- **THEN** the request is refused until it has finished

#### Scenario: Adding twice
- **WHEN** the owner adds a photo to a gallery that already holds it
- **THEN** the request succeeds and nothing changes

### Requirement: Adding says who will see the photo first
Before a photo is added to a gallery, the member SHALL be told in plain words the name of the legacy, that every member of it will be able to see the photo, and that members may be invited to tell its story. The member SHALL be able to decline without anything changing. When the story is in several legacies the member SHALL choose among those they belong to by name.

#### Scenario: One legacy
- **WHEN** the owner chooses "Add to gallery" on a photo whose story is in one legacy they belong to
- **THEN** a confirmation names that legacy and says all its members can see the photo, and nothing is added until the owner agrees

#### Scenario: Declining
- **WHEN** the owner chooses "Not now" on the confirmation
- **THEN** the photo is in no more galleries than before

#### Scenario: Several legacies
- **WHEN** the owner's story is in two legacies they both belong to
- **THEN** they can choose either by name, or both in turn

### Requirement: The owner can take a photo out of a gallery
The owner SHALL be able to remove a photo from the gallery of a legacy without deleting it. The photo SHALL stay with its owner and on every story that carries it. Other members' attachments of the photo SHALL be removed from stories that no longer have the photo in a gallery of any of their legacies, and the owner's own attachments SHALL stay. A photo that is a legacy's profile or background image SHALL NOT be removed from that legacy's gallery until that is changed. Anyone other than the owner SHALL be refused.

#### Scenario: Removing from a gallery
- **WHEN** the owner removes a photo from a legacy's gallery
- **THEN** the photo is no longer in that gallery for its members, is still on the owner's stories, and is not deleted

#### Scenario: Another member's attachment depended on the gallery
- **WHEN** another author had attached the photo to their story because it was in that gallery, and the owner removes it
- **THEN** the photo is removed from that author's story, and that story's readers and the author see the change

#### Scenario: A second gallery still holds the photo
- **WHEN** another author's story is in two legacies, the photo is in both galleries, and the owner removes it from one
- **THEN** the attachment stays

#### Scenario: Profile image
- **WHEN** the owner removes a photo that is the legacy's profile image
- **THEN** the request is refused with a message saying to change the profile image first, and nothing changes

#### Scenario: Not the owner
- **WHEN** a member who is not the owner tries to remove a photo from a gallery
- **THEN** the request is refused and nothing changes

### Requirement: Changes reach members through sync
Adding a photo to a gallery SHALL appear in that legacy's snapshot and sync as a new photo for members who may read it. Removing it SHALL appear as the photo leaving the gallery, and any attachment removed with it SHALL appear as an update to its story.

#### Scenario: A member syncs after an add
- **WHEN** a member of the legacy syncs after the owner adds a photo to its gallery
- **THEN** the photo is in the gallery in their view

#### Scenario: A member syncs after a removal
- **WHEN** a member of the legacy syncs after the owner removes a photo from its gallery
- **THEN** the photo is not in the gallery in their view, and a story that lost an attachment shows the update

### Requirement: Photo questions follow gallery membership
A photo added to a gallery SHALL be subject to the photo question rule as any gallery photo is. No other rule SHALL change, and the confirmation in "Adding says who will see the photo first" SHALL be the only place members are told of this.

#### Scenario: A story photo that readers cannot read
- **WHEN** a photo on a member's private story is added to a gallery
- **THEN** members of that legacy who cannot read the story may be asked for the photo's story, as for any untold gallery photo

#### Scenario: A photo on a story readers can read
- **WHEN** a photo on a published story that members of the legacy can read is added to its gallery
- **THEN** those members are not asked for its story
