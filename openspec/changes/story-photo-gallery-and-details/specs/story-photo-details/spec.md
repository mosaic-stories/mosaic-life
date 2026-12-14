## ADDED Requirements

### Requirement: A photo on a story opens its details
Choosing a photo on a story SHALL show the photo larger together with its details: caption, date taken and place. It SHALL offer next and previous among the story's photos and a way to close. The details SHALL be the same as the gallery shows for that photo. Tags, people, profile image, favourites and delete SHALL stay in the gallery.

#### Scenario: Opening a story photo
- **WHEN** a reader chooses a photo on a story
- **THEN** the photo is shown larger with its caption, date and place where they exist, and they can move to the story's other photos or close it

#### Scenario: Gallery tools are not shown
- **WHEN** a photo is opened from a story
- **THEN** no way to tag people, set a profile image, favourite or delete the photo is offered there

#### Scenario: Same details in both places
- **WHEN** the owner uses a suggested date on a photo from the story viewer and then opens the same photo in the gallery
- **THEN** the gallery shows the same date

### Requirement: The owner can fix a photo's details from the story
The photo's owner SHALL be able to edit its caption, date taken and place from the story viewer. Everyone else who can read the photo SHALL see them without controls to change them. The uploader SHALL see the date and place suggestions and the preparation state, as in the gallery, and no one else SHALL.

#### Scenario: The owner edits a caption
- **WHEN** the owner changes a photo's caption from a story
- **THEN** the new caption shows on the story, in the gallery if the photo is in one, and to every member who reads it

#### Scenario: A reader cannot edit
- **WHEN** a member who is not the owner opens the photo from the story
- **THEN** no control to change the caption, date or place is offered

#### Scenario: Suggestions stay private
- **WHEN** a member who is not the uploader opens the photo from a story
- **THEN** no date or place suggestion is shown, however the uploader treated them

#### Scenario: Preparing
- **WHEN** the owner opens a photo whose location removal has not finished
- **THEN** the viewer says it is being prepared, and other members do not see the photo on the story until it is ready

### Requirement: A photo in no gallery is described only when its owner asks
A photo that is in no gallery SHALL be described only at the request of its owner. Once it is in a gallery of a legacy the member belongs to, the rule for gallery photos SHALL apply. A description that exists SHALL be shown, labelled as written automatically, to every member who can read the photo, and removed by the member who asked or the owner. A request by anyone else for a photo in no gallery SHALL be refused, and the control to ask SHALL NOT be offered to them.

#### Scenario: The owner asks from a story
- **WHEN** the owner chooses "Describe this photo" on a photo in no gallery
- **THEN** a description is written as for a gallery photo, labelled "Described automatically", and recorded against the owner in the usage ledger

#### Scenario: An advocate cannot ask
- **WHEN** an advocate of the story's legacy opens another member's photo that is in no gallery
- **THEN** no way to ask for a description is offered, and a request made directly is refused

#### Scenario: After adding to a gallery
- **WHEN** the owner adds the photo to a gallery and an advocate of that legacy opens it
- **THEN** the advocate can ask for a description

#### Scenario: Readers see it
- **WHEN** a description exists and a member who reads the story opens the photo
- **THEN** the description is shown with its label, and the photo's image shows it as its alternative text

#### Scenario: Removing it
- **WHEN** the owner removes a description another member had asked for, or the requester removes their own
- **THEN** it is deleted, and the owner can ask again

#### Scenario: No AI available
- **WHEN** the owner asks on an instance with no AI provider
- **THEN** the viewer says the description is waiting, in calm words, and nothing else about the photo changes

### Requirement: The viewer offers adding and removing from galleries
The viewer SHALL offer "Add to gallery" to the owner of a photo that can be added, and "Remove from gallery" to the owner of a photo in a gallery of a legacy they can name, each as described in `gallery-membership`. Members who are not the owner SHALL be offered neither, and the viewer SHALL say nothing about galleries to a reader who is not a member of the legacy that holds the photo.

#### Scenario: The owner of a story photo
- **WHEN** the owner opens a photo of theirs that is in no gallery
- **THEN** they are offered "Add to gallery"

#### Scenario: The photo is already in a gallery
- **WHEN** the owner opens a photo of theirs that is already in the gallery of the legacy they are viewing
- **THEN** they are offered "Remove from gallery" and not "Add to gallery" for that legacy

#### Scenario: A reader
- **WHEN** a member who is not the owner opens the photo
- **THEN** no gallery control is shown

#### Scenario: A reader outside the gallery's legacy
- **WHEN** a reader who reaches a story only through a link and is not a member of the legacy whose gallery holds the photo opens it
- **THEN** nothing about that gallery is shown to them
