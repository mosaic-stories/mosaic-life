## ADDED Requirements

### Requirement: A recording capture can carry photos for its draft
A recording capture SHALL be able to name up to ten photos when it is created. Each photo SHALL be one the member may attach to a story in the capture's legacy under `story-attachments`, checked when the capture is created. When the capture creates its draft, it SHALL attach each named photo that may still be attached as an `illustration`, after the recording's source attachment and in the order named. A photo that can no longer be attached SHALL be skipped without failing the capture. Naming photos SHALL NOT change who can read the recording, its transcript or the photos.

#### Scenario: Recording the story of a photo
- **WHEN** a member creates a recording capture naming a gallery photo of the legacy and the draft is made
- **THEN** the draft carries the recording as its source and the photo as an illustration

#### Scenario: Photo the member may not attach
- **WHEN** a member creates a recording capture naming a photo in no gallery of the legacy that another member owns
- **THEN** the capture is refused with 422 and nothing is stored

#### Scenario: Photo deleted while transcribing
- **WHEN** a named photo is deleted by its owner before the draft is made
- **THEN** the draft is made with the recording and without that photo
