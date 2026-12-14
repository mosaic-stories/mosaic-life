## ADDED Requirements

### Requirement: A member can upload many photos at once
The legacy's Media section SHALL let a member who may add media to the legacy choose up to 50 photos in one selection, by file picker or by dropping them. Each photo SHALL upload independently and show its own progress. A photo that fails SHALL be listed with its reason and SHALL be retryable or removable without affecting the others. Photos that finish SHALL appear in the gallery without waiting for the rest.

#### Scenario: Twelve photos chosen
- **WHEN** a member chooses twelve photos in the Media section
- **THEN** each photo shows its own progress, and each appears in the gallery as soon as it finishes

#### Scenario: One photo fails
- **WHEN** one of twelve photos fails to upload because the connection dropped
- **THEN** the other eleven complete, the failed one is listed with a retry, and retrying uploads only that photo

#### Scenario: Too many photos
- **WHEN** a member chooses 60 photos
- **THEN** the first 50 are queued and the member is told calmly that the other 10 can be chosen once these finish

#### Scenario: Unsupported file
- **WHEN** a member chooses a HEIC file on a desktop browser
- **THEN** that file is not uploaded, the member is asked to export it as a JPEG, and the other photos upload

### Requirement: Uploads use the published contract
Bulk upload SHALL use the World API's media upload operations through the generated client, placing each photo in the legacy's gallery, so a client that is not a browser can upload the same way. A single photo's details, its preparation state and its description SHALL be readable through a World API operation.

#### Scenario: Upload path
- **WHEN** the web app uploads a batch of photos
- **THEN** every request it makes for them, other than the transfer of file bytes to storage, is a World API operation made through the client

#### Scenario: Reading one photo
- **WHEN** a client reads one photo it may read through the World API
- **THEN** it receives the photo's details, and, when the client is its uploader, whether it is still being prepared and its suggestions

### Requirement: The date and place a photo carries are read from the file
After an image is stored, the system SHALL read from the file the date it was taken and its GPS position, if present. The date SHALL be kept as a suggestion. The position SHALL be turned into a town-level place name (a town or city, its region and country) found without calling any outside service. The exact coordinates SHALL NOT be stored. Reading a file's details SHALL NOT call a language model. A page captured for `story-capture` SHALL carry no suggestions.

#### Scenario: Phone photo with date and location
- **WHEN** a member uploads a photo whose file records 14 July 2018 and a position in Dayton, Ohio
- **THEN** the photo carries the suggestions "14 July 2018" and "near Dayton, Ohio, United States", and no coordinates are stored anywhere

#### Scenario: Scanned print without details
- **WHEN** a member uploads a scan whose file records no date and no position
- **THEN** the photo carries no suggestions

#### Scenario: Position far from any town
- **WHEN** a photo's position is more than 50 km from any town in the table
- **THEN** the place suggestion names only the region or country, or is absent

#### Scenario: Captured letter page
- **WHEN** a member photographs a letter for a page capture with a phone that records its position
- **THEN** the stored page has no GPS fields and carries no date or place suggestion

### Requirement: Suggestions are offered only to the uploader and never become facts on their own
A photo's date and place suggestions SHALL be shown only to the member who uploaded it. The uploader SHALL be able to use a suggestion, which fills the photo's date or location, or dismiss it, which removes the suggestion for good. A suggestion SHALL NOT fill a photo's date or location, appear to other members, or be gathered into the knowledge layer unless the uploader uses it.

#### Scenario: Uploader uses the date
- **WHEN** the uploader uses the suggested date "14 July 2018"
- **THEN** the photo's date reads "14 July 2018" for everyone who can see the photo

#### Scenario: Another member opens the photo
- **WHEN** a member who did not upload the photo opens its details
- **THEN** they see no date or place suggestion

#### Scenario: Re-photographed print
- **WHEN** the uploader dismisses the date suggestion on a phone photo of a 1970s print
- **THEN** the suggestion is gone, the photo's date stays empty, and it is not offered again

#### Scenario: Knowledge untouched
- **WHEN** a photo carrying a place suggestion is uploaded
- **THEN** no entity or claim is created in the knowledge layer

### Requirement: Location is removed from stored photos
The system SHALL remove GPS fields, camera owner name and camera serial number from every stored image file, including captured pages, keeping its pixels, orientation and date. Readers who download the photo SHALL receive the file without them. Where storage keeps earlier versions of an object, the version that held the location SHALL be deleted when the cleaned file replaces it.

#### Scenario: Downloading a photo
- **WHEN** a member downloads a photo that was uploaded with GPS fields
- **THEN** the downloaded file has no GPS fields and shows the same picture the same way up

#### Scenario: Versioned storage
- **WHEN** a photo with GPS fields is cleaned in a bucket that keeps object versions
- **THEN** no version of the object with GPS fields remains

### Requirement: A new photo is held back until its details are read
A newly uploaded image SHALL be visible only to its uploader until its file details have been read and its location removed. The uploader SHALL see that the photo is still being prepared. If preparation keeps failing, the photo SHALL stay with the uploader, who SHALL be able to retry or remove it. Photos that existed before this change SHALL stay visible while they are cleaned in the background. Other members SHALL learn of a new photo through sync only once it is prepared.

#### Scenario: Another member looks too soon
- **WHEN** a member opens the gallery while a photo another member just uploaded is still being prepared
- **THEN** that photo is not listed and its content cannot be fetched by them

#### Scenario: Preparation completes
- **WHEN** preparation of the photo completes
- **THEN** every member who can see the legacy's media sees the photo, and their next sync contains it

#### Scenario: Preparation keeps failing
- **WHEN** preparation of a photo has failed on every attempt
- **THEN** the uploader sees that it could not be prepared, with a retry and a remove, and no other member sees it

#### Scenario: Trying again
- **WHEN** the uploader chooses to try again on a photo whose preparation failed
- **THEN** preparation runs again, and the photo is released to others if it succeeds

#### Scenario: Existing photo during cleanup
- **WHEN** a photo uploaded before this change is waiting to be cleaned
- **THEN** members who could see it before still see it

### Requirement: A contributor can ask for a photo description
A member who can read a photo and may contribute to one of its legacies SHALL be able to ask for a description. The description SHALL be written from the image alone. It SHALL describe only what can be seen, SHALL transcribe visible writing, and SHALL NOT name or guess who anyone is, their age or their relationships. It SHALL be stored beside the photo, readable by whoever can read the photo, labelled as written by a machine, and used as the photo's alternative text. The member who asked and the photo's owner SHALL be able to remove it, after which a contributor MAY ask again. A photo SHALL have at most one description, and SHALL NOT be described unless someone asks.

#### Scenario: Asking for a description
- **WHEN** a contributor asks for a description of a photo of a picnic
- **THEN** a short description of what is visible appears on the photo, labelled as written automatically, and the request is recorded against that member in the usage ledger

#### Scenario: Faces in the photo
- **WHEN** a described photo shows three people
- **THEN** the description mentions three people and names none of them

#### Scenario: Admirer
- **WHEN** an `admirer` with no contributor role in any of the photo's legacies opens a photo
- **THEN** no way to ask for a description is offered, and a request made directly is refused

#### Scenario: Already described or on its way
- **WHEN** a contributor asks for a description of a photo that has one, or whose description is queued or waiting
- **THEN** no second description is requested, and the member is shown the current one or its state

#### Scenario: Asking again after removal
- **WHEN** the owner removes a photo's description and a contributor then asks for one
- **THEN** a new description is written

#### Scenario: Bulk upload
- **WHEN** a member uploads fifty photos
- **THEN** no description is written for any of them and no model request is made

### Requirement: Descriptions wait calmly when AI is unavailable
When no AI provider is configured, or the member has no allowance left, a description request SHALL wait rather than fail, and the photo SHALL be unaffected. The member SHALL see that the description is waiting, in calm words.

#### Scenario: No provider configured
- **WHEN** a contributor asks for a description on an instance with no AI provider
- **THEN** the photo shows that its description is waiting, and the photo, its date, place and questions behave as before

### Requirement: Photo details and descriptions follow the member's data
The data export SHALL include each exported photo's date and location, and the descriptions attached to photos the member owns. Deleting a photo SHALL delete its description. Date and place suggestions SHALL NOT be exported to anyone but the uploader.

#### Scenario: Export
- **WHEN** a member who uploaded a described photo requests a data export
- **THEN** the export includes the photo's date, location and description

### Requirement: Inline story images become illustration attachments
An image shown inline in a story body SHALL be attached to that story as an illustration when the story's author may attach it under `story-attachments`: an image the author owns, or a prepared photo in the gallery of one of the story's legacies. This SHALL hold for stories that existed before this change and whenever a story's content is saved. Any other inline image SHALL NOT be attached. Removing an image from the body SHALL NOT detach it. Attaching SHALL NOT call a language model.

#### Scenario: Existing story with an inline photo
- **WHEN** this change is deployed and a published story's body shows a photo its author uploaded
- **THEN** that photo is attached to the story as an illustration, and readers of the story can open it

#### Scenario: Photo inserted while editing
- **WHEN** an author inserts one of their own photos into a story body and the story saves
- **THEN** the photo is attached to the story as an illustration

#### Scenario: Another member's gallery photo in the body
- **WHEN** a story body shows a photo another member placed in the gallery of the story's legacy
- **THEN** the photo is attached as an illustration, and a reader who cannot see that gallery still cannot open it

#### Scenario: Someone else's private photo in the body
- **WHEN** a story body shows a photo uploaded by another member that is in no gallery of the story's legacies
- **THEN** no attachment is created for it

#### Scenario: Image removed from the body
- **WHEN** an author deletes an inline photo from the body and the story saves
- **THEN** the photo stays attached until the author detaches it

#### Scenario: Running the backfill twice
- **WHEN** the backfill runs a second time
- **THEN** no attachment is added or changed
